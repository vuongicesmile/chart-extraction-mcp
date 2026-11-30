from uuid import uuid4

import httpx
import pymupdf
from conftest import bar_pdf
from starlette.testclient import TestClient

from app.main import create_app
from app.settings import Settings

HEADERS = {"Accept": "application/json, text/event-stream", "Authorization": "Bearer allowed"}


def rpc(client, method, params=None, headers=None):
    return client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params or {},
        },
        headers=HEADERS if headers is None else headers,
    )


def test_mcp_streamable_http_discovery_permissions_source_and_cache(tmp_path, sample_pdf):
    file_id = str(uuid4())
    file_calls = []

    def upstream(request):
        if request.url.path == "/api/v1/auths/":
            valid = request.headers.get("Authorization") in ("Bearer allowed", "Bearer viewer")
            return httpx.Response(200 if valid else 401, json={"id": "verified"} if valid else {})
        file_calls.append(request.url.path)
        if (
            request.url.path != f"/api/v1/files/{file_id}/content"
            or request.headers.get("Authorization") != "Bearer allowed"
        ):
            return httpx.Response(404)
        return httpx.Response(
            200,
            content=sample_pdf,
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''B%C3%A1o-c%C3%A1o.pdf",
            },
        )

    app = create_app(
        Settings(
            cache_path=tmp_path / "data.sqlite3",
            allowed_hosts="testserver",
            openwebui_url="http://webui.local",
            openwebui_public_url="http://webui.local",
        ),
        transport=httpx.MockTransport(upstream),
    )
    with TestClient(app) as client:
        assert rpc(client, "tools/list", headers={"Accept": HEADERS["Accept"]}).status_code == 401
        assert (
            rpc(
                client,
                "tools/list",
                headers={
                    **HEADERS,
                    "Authorization": "Bearer expired",
                },
            ).status_code
            == 401
        )
        assert (
            rpc(client, "tools/list", headers={**HEADERS, "Host": "invalid.local"}).status_code
            == 421
        )
        initialized = rpc(
            client,
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {
                    "name": "test",
                    "version": "1",
                },
            },
        )
        assert initialized.status_code == 200
        assert initialized.json()["result"]["serverInfo"]["name"] == "Chart Extraction"
        discovery = rpc(client, "tools/list").json()["result"]["tools"]
        assert {t["name"] for t in discovery} == {
            "list_document_charts",
            "extract_chart",
            "get_chart_source",
        }
        assert all("ctx" not in t["inputSchema"]["properties"] for t in discovery)
        listing = rpc(
            client,
            "tools/call",
            {
                "name": "list_document_charts",
                "arguments": {"file_id": file_id},
            },
        ).json()["result"]["structuredContent"]
        [chart] = listing["charts"]
        assert listing["source_file"] == "Báo-cáo.pdf"
        assert chart["page"] == 1
        call = {
            "name": "extract_chart",
            "arguments": {
                "file_id": file_id,
                "chart_id": chart["chart_id"],
                "question": "Q2 revenue?",
            },
        }
        result = rpc(client, "tools/call", call).json()["result"]["structuredContent"]
        assert result["chart"]["values"][1]["value"] == 50
        assert not result["cached"]
        second = rpc(client, "tools/call", call).json()["result"]["structuredContent"]
        assert second["cached"]
        denied = rpc(
            client,
            "tools/call",
            call,
            {
                **HEADERS,
                "Authorization": "Bearer viewer",
            },
        ).json()["result"]
        assert denied["isError"]
        assert "unavailable" in denied["content"][0]["text"]
        assert "values" not in denied
        source = rpc(
            client,
            "tools/call",
            {
                "name": "get_chart_source",
                "arguments": {"file_id": file_id, "chart_id": chart["chart_id"]},
            },
        ).json()["result"]["structuredContent"]
        assert (
            source["source"]["url"] == f"http://webui.local/api/v1/files/{file_id}/content#page=1"
        )
        before_invalid = len(file_calls)
        invalid = rpc(
            client,
            "tools/call",
            {
                "name": "list_document_charts",
                "arguments": {"file_id": "../../file.pdf"},
            },
        ).json()["result"]
        assert invalid["isError"]
        assert len(file_calls) == before_invalid
        assert len(file_calls) == 5


# Thử end-to-end bằng MCP vì model thường chỉ truyền số hình và metadata chat.
# Đầu vào — Hai hình nằm đảo thứ tự, tệp ở nhánh chat. Đầu ra — Đúng trang hoặc lỗi rõ ràng.
def test_chart_number_and_pdf_from_chat_branch(tmp_path):
    file_id, other_id, chat_id, user_id, reply_id, followup_id = (str(uuid4()) for _ in range(6))
    attachment = {"id": file_id, "name": "report.pdf", "type": "file"}
    other = {"id": other_id, "name": "other.pdf", "type": "file"}
    # In Hình 2 trước Hình 1 để test phát hiện nhầm số caption với số trang hoặc vị trí.
    with (
        pymupdf.open() as pdf,
        pymupdf.open(stream=bar_pdf((10, 30, 80), figure=2)) as first,
        pymupdf.open(stream=bar_pdf(empty_first=True)) as second,
    ):
        pdf.insert_pdf(first)
        pdf.insert_pdf(second)
        content = pdf.tobytes()

    # Cố ý đặt tệp khác ở cấp chat để bắt hồi quy bỏ qua tệp của nhánh đang hỏi.
    chat = {
        "files": [other],
        "history": {
            "messages": {
                user_id: {"id": user_id, "role": "user", "files": [attachment]},
                reply_id: {"id": reply_id, "role": "assistant", "parentId": user_id},
                followup_id: {"id": followup_id, "role": "user", "parentId": reply_id},
            }
        },
    }
    downloads = []

    # Mock quyền chat riêng với xác thực phiên để chứng minh bearer hợp lệ vẫn có thể bị từ chối.
    def upstream(request):
        allowed = request.headers["Authorization"] == "Bearer allowed"
        if request.url.path == "/api/v1/auths/":
            return httpx.Response(200)
        if request.url.path == f"/api/v1/chats/{chat_id}":
            return httpx.Response(200, json={"chat": chat}) if allowed else httpx.Response(401)
        downloads.append(request.url.path)
        assert request.url.path == f"/api/v1/files/{file_id}/content"
        assert allowed
        return httpx.Response(200, content=content)

    app = create_app(
        Settings(cache_path=tmp_path / "cache.db", allowed_hosts="testserver"),
        transport=httpx.MockTransport(upstream),
    )
    headers = {**HEADERS, "X-Chart-Chat-Id": chat_id, "X-Chart-Message-Id": reply_id}

    def extract(client, question, request_headers, **arguments):
        params = {"name": "extract_chart", "arguments": {"question": question, **arguments}}
        return rpc(client, "tools/call", params, request_headers).json()["result"]

    with TestClient(app) as client:
        # Chỉ dùng câu hỏi, kỳ vọng Hình 1 nằm ở trang 3.
        first = extract(client, "Biểu đồ số 1 có những số liệu gì?", headers)["structuredContent"]
        assert first["source"]["page"] == 3
        assert first["chart"]["unit"] == "USD"
        assert first["display_values"] == ["Q1: 25 USD", "Q2: 50 USD", "Q3: 75 USD"]
        assert [(row["label"], row["value"]) for row in first["chart"]["values"]] == [
            ("Q1", 25),
            ("Q2", 50),
            ("Q3", 75),
        ]
        # Câu nối tiếp dùng tệp từ lượt trước và đối số chart_number=2.
        second = extract(
            client,
            "Còn biểu đồ kia?",
            {**headers, "X-Chart-Message-Id": followup_id},
            chart_number=2,
        )["structuredContent"]
        assert second["source"]["page"] == 1
        assert [row["value"] for row in second["chart"]["values"]] == [10, 30, 80]
        # Trường hợp model truyền cả trang sai phải trả lỗi thay vì lấy số của Hình 2.
        mismatch = extract(client, "Chart 1", headers, chart_number=1, page_number=1)
        assert mismatch["isError"]
        assert "numbered 2, not 1" in mismatch["content"][0]["text"]
        # Từ chối chat ngoài quyền và chat có nhiều tệp, tránh tải PDF khi chưa chọn được nguồn.
        denied = extract(client, "Chart 1", {**headers, "Authorization": "Bearer viewer"})
        assert denied["isError"]
        assert "Chat unavailable" in denied["content"][0]["text"]
        chat["history"]["messages"][user_id]["files"].append(other)
        ambiguous = extract(client, "Chart 1", headers)
        assert ambiguous["isError"]
        assert "Multiple PDFs" in ambiguous["content"][0]["text"]
        assert len(downloads) == 3
