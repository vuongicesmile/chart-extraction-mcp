"""uv run pytest -qs tests/live_openwebui.py (Docker, Open WebUI v0.13.4)."""

import os
import secrets
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pymupdf
import pytest

# Dùng lại fixture ReportLab và fixture cột; không cần model Vision hay token nhà cung cấp.
from conftest import bar_pdf
from test_pie_chart import pie_pdf
from test_tables import inventory_pdf, nested_pdf


def test_upload_index_retrieve_reindex_and_delete():
    # Tên ngẫu nhiên bảo vệ volume của người dùng; chỉ dọn stack được tạo trong lần test này.
    project = f"chart-e2e-{uuid4().hex[:10]}"
    compose = [
        "docker",
        "compose",
        "-f",
        str(Path(__file__).resolve().parents[1] / "integration" / "compose.yml"),
        "-p",
        project,
    ]
    env = {
        **os.environ,
        "CHART_INGESTION_KEY": secrets.token_urlsafe(32),
        "CHART_ENRICHMENT_ENABLED": "true",
        "WEBUI_SECRET_KEY": secrets.token_urlsafe(32),
    }

    def run(*args):
        return subprocess.check_output([*compose, *args], env=env, text=True).strip()

    def start():
        run("up", "-d")
        host = "http://" + run("port", "webui", "8080")
        for _ in range(180):
            try:
                if httpx.get(host + "/health", timeout=2).is_success:
                    return host
            except httpx.TransportError:
                pass
            time.sleep(1)
        pytest.fail("Open WebUI did not become healthy")

    def signup(client, name, admin=None):
        password = secrets.token_urlsafe(24)
        response = client.post(
            "/api/v1/auths/add" if admin else "/api/v1/auths/signup",
            headers=admin,
            json={
                "name": name,
                "email": f"{name}@example.org",
                "password": password,
                "role": "user",
            },
        )
        response.raise_for_status()
        if admin:
            response = client.post(
                "/api/v1/auths/signin", json={"email": f"{name}@example.org", "password": password}
            )
            response.raise_for_status()
        client.cookies.clear()
        return {"authorization": "Bearer " + response.json()["token"]}

    with pymupdf.open() as pdf:
        for content in (bar_pdf(), pie_pdf((216, 90, 54))):
            with pymupdf.open(stream=content, filetype="pdf") as part:
                pdf.insert_pdf(part)
        payload = pdf.tobytes()

    def upload(client, owner, filename="report.pdf", body=payload, mime="application/pdf"):
        response = client.post(
            "/api/v1/files/?process_in_background=false",
            headers=owner,
            files={"file": (filename, body, mime)},
        )
        response.raise_for_status()
        return response.json()["id"]

    try:
        run("build", "--quiet")
        with httpx.Client(base_url=start(), timeout=180, trust_env=False) as client:
            admin = signup(client, "admin")
            owner, other = signup(client, "owner", admin), signup(client, "viewer", admin)
            file_id = upload(client, owner)
            file_url = f"/api/v1/files/{file_id}"
            manifest = client.get(file_url + "/charts", headers=owner)
            manifest.raise_for_status()
            cold = manifest.json()
            assert cold["complete"] and [c["source"]["page"] for c in cold["charts"]] == [1, 2], (
                cold
            )
            assert cold["cache_hits"] == 0 and cold["fallback_counts"] == {"vision": 0, "ocr": 0}
            assert client.get(file_url + "/content", headers=owner).content == payload
            assert client.get(file_url + "/charts", headers=other).status_code == 404
            assert client.get(file_url + "/data/content", headers=other).status_code == 404
            full = client.get(file_url + "/data/content", headers=owner).json()["content"]
            assert (
                full.index("### Chart:")
                < full.index("The comparison uses")
                < full.index("Largest slice: blue")
            )
            query = {
                "collection_name": "file-" + file_id,
                "query": "largest colored slice percentages pie blue market share",
                "hybrid": False,
                "k": 1,
            }

            def search(body):
                response = client.post("/api/v1/retrieval/query/doc", json=body, headers=owner)
                response.raise_for_status()
                return response.json()

            assert (
                client.post("/api/v1/retrieval/query/doc", json=query, headers=other).status_code
                == 403
            )
            baseline = search({**query, "k": 100})
            indexed = [m for m in baseline["metadatas"][0] if m.get("content_type") == "chart"]
            assert len(indexed) == 2 and all(m["file_id"] == file_id and m["bbox"] for m in indexed)
            response = client.post(
                "/api/v1/retrieval/process/file", headers=owner, json={"file_id": file_id}
            )
            response.raise_for_status()
            warm = client.get(file_url + "/charts", headers=owner).json()
            assert warm["cache_hits"] == 2
            assert set(search({**query, "k": 100})["ids"][0]) == set(baseline["ids"][0])
            # Kiểm tra cả hai đường thêm Knowledge. Mỗi collection phải giữ nguyên hai bảng.
            for suffix in ("file/add", "files/batch/add"):
                kb = client.post(
                    "/api/v1/knowledge/create",
                    headers=admin,
                    json={"name": suffix, "description": "chart ingestion fixture"},
                )
                kb.raise_for_status()
                kb_id = kb.json()["id"]
                entry = {"file_id": file_id}
                added = client.post(
                    f"/api/v1/knowledge/{kb_id}/{suffix}",
                    headers=admin,
                    json=[entry] if "batch" in suffix else entry,
                )
                added.raise_for_status()
                hits = client.post(
                    "/api/v1/retrieval/query/doc",
                    headers=admin,
                    json={**query, "collection_name": kb_id, "k": 100},
                )
                hits.raise_for_status()
                assert (
                    len(
                        [m for m in hits.json()["metadatas"][0] if m.get("content_type") == "chart"]
                    )
                    == 2
                )
            # Tắt hẳn dịch vụ chart: query vẫn phải lấy được giá trị từ Chroma và manifest từ SQL.
            run("stop", "chart")
            best = search(query)
            assert (
                best["metadatas"][0][0]["chart_type"] == "pie"
                and "≈60.0%" in best["documents"][0][0]
            )
            revenue = search(
                {**query, "query": "Revenue by quarter Q3 75 USD printed labels", "k": 3}
            )
            assert any("75.0 USD" in hit for hit in revenue["documents"][0])
            assert len(client.get(file_url + "/charts", headers=owner).json()["charts"]) == 2
            print(
                f"Cold {cold['duration_ms']} ms; warm {warm['duration_ms']} ms; indexed {len(baseline['ids'][0])} chunks; top-1 pie."
            )
            failed_id = upload(client, owner)
            failed_url = f"/api/v1/files/{failed_id}"
            assert client.get(failed_url + "/charts", headers=owner).json()["complete"] is False
            assert (
                "Quarterly revenue"
                in client.get(failed_url + "/data/content", headers=owner).json()["content"]
            )
            # Thay giới hạn để giảm số chart của cùng UUID, bắt lỗi còn vector phiên bản cũ.
            env["CHART_MAX_CHARTS"] = "1"
            run("up", "-d", "chart")
            for _ in range(30):
                try:
                    run(
                        "exec",
                        "-T",
                        "chart",
                        "python",
                        "-c",
                        "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/health')",
                    )
                    break
                except subprocess.CalledProcessError:
                    time.sleep(1)
            again = client.post(
                "/api/v1/retrieval/process/file", headers=owner, json={"file_id": file_id}
            )
            again.raise_for_status()
            limited = client.get(file_url + "/charts", headers=owner).json()
            assert (
                not limited["complete"]
                and limited["total_detected_charts"] == 2
                and len(limited["charts"]) == 1
            )
            revised = search({**query, "k": 100})
            assert sum(m.get("content_type") == "chart" for m in revised["metadatas"][0]) == 1
            assert any("Synthetic pie chart" in t for t in revised["documents"][0])
            assert all("≈60.0%" not in t for t in revised["documents"][0])
            # Ngân sách nhỏ buộc tách ba hàng. SQL chỉ chứa một tiêu đề, ba chunk index đều có nguồn.
            configured = client.post(
                "/api/v1/retrieval/config/update",
                headers=admin,
                json={"CHUNK_SIZE": 240, "CHUNK_OVERLAP": 20},
            )
            configured.raise_for_status()
            client.post(
                "/api/v1/retrieval/process/file", headers=owner, json={"file_id": file_id}
            ).raise_for_status()
            full = client.get(file_url + "/data/content", headers=owner).json()["content"]
            assert full.count("### Chart: Revenue by quarter") == 1
            split = search({**query, "k": 100})
            parts = [
                (m["chart_part"], body)
                for m, body in zip(split["metadatas"][0], split["documents"][0], strict=True)
                if m.get("content_type") == "chart"
            ]
            assert len(parts) == 3
            for i, body in sorted(parts):
                assert f"| Q{i + 1} |" in body and "- Unit: USD" in body and "- Source: " in body
            # Knowledge khôi phục cả ba phần từ manifest và dọn dữ liệu cũ cùng file_id.
            client.post(
                "/api/v1/retrieval/process/file",
                headers=admin,
                json={"file_id": file_id, "collection_name": kb_id},
            ).raise_for_status()
            kb_hits = client.post(
                "/api/v1/retrieval/query/doc",
                headers=admin,
                json={**query, "k": 100, "collection_name": kb_id},
            ).json()
            assert sorted(
                m["chart_part"] for m in kb_hits["metadatas"][0] if m.get("content_type") == "chart"
            ) == [0, 1, 2]
            # Cùng truy vấn cho bảng thật trong PDF và bảng Markdown độc lập. Ở top-1 phải
            # thấy tên cột cùng hàng cuối, kể cả khi những hàng đầu nằm ở chunk khác.
            header = "| Product | Units in stock | Unit price (USD) |"
            target = "| Aurora telescope | 417 | 26.75 |"
            md = "\n".join(
                [
                    header,
                    "|---|---|---|",
                    *(f"| Standard item {n} | 20 | 1.50 |" for n in range(18)),
                    target,
                ]
            )
            for name, body, mime in (
                ("inventory.pdf", inventory_pdf(), "application/pdf"),
                ("inventory.md", md.encode(), "text/markdown"),
            ):
                tid = upload(client, owner, name, body, mime)
                tq = {
                    "collection_name": "file-" + tid,
                    "query": "Aurora telescope units in stock and unit price",
                    "hybrid": False,
                    "k": 1,
                }
                best = search(tq)
                assert target in best["documents"][0][0] and header in best["documents"][0][0], best
                all_hits = search({**tq, "k": 100})
                table_hits = [
                    v
                    for m, v in zip(all_hits["metadatas"][0], all_hits["documents"][0], strict=True)
                    if m.get("content_type") == "table"
                ]
                assert len(table_hits) > 1 and all(header in v for v in table_hits)
                assert sum("Aurora telescope" in v for v in all_hits["documents"][0]) == 1
                assert (
                    client.post("/api/v1/retrieval/query/doc", headers=other, json=tq).status_code
                    == 403
                )
                print(
                    f"{name}: {len(table_hits)} table chunks; top-1 contains headers and 417 / 26.75."
                )
                if name.endswith(".pdf"):
                    full_table = client.get(
                        f"/api/v1/files/{tid}/data/content", headers=owner
                    ).json()["content"]
                    assert full_table.count(header) == 1 and full_table.count(target) == 1
                    assert (
                        full_table.index("Warehouse inventory")
                        < full_table.index(target)
                        < full_table.index("Closing note")
                    )
                # Cả native PDF lẫn Markdown phải khôi phục được nguyên header khi re-index/đưa vào Knowledge.
                client.post(
                    "/api/v1/retrieval/process/file", headers=owner, json={"file_id": tid}
                ).raise_for_status()
                assert set(search({**tq, "k": 100})["ids"][0]) == set(all_hits["ids"][0])
                client.post(
                    "/api/v1/retrieval/process/file",
                    headers=admin,
                    json={"file_id": tid, "collection_name": kb_id},
                ).raise_for_status()
                kb_table = client.post(
                    "/api/v1/retrieval/query/doc",
                    headers=admin,
                    json={**tq, "collection_name": kb_id, "k": 100},
                ).json()
                copied = [
                    doc
                    for meta, doc in zip(
                        kb_table["metadatas"][0], kb_table["documents"][0], strict=True
                    )
                    if meta["file_id"] == tid and meta.get("content_type") == "table"
                ]
                assert sorted(copied) == sorted(table_hits)
            # Bảng lồng phải vào index với context cha, không chỉ có trong manifest.
            nested_id = upload(client, owner, "nested.pdf", nested_pdf())
            nested_query = {
                "collection_name": "file-" + nested_id,
                "query": "North Aurora product USD 417",
                "hybrid": False,
                "k": 100,
            }
            nested_hits = search(nested_query)
            child_hits = [
                text
                for meta, text in zip(
                    nested_hits["metadatas"][0], nested_hits["documents"][0], strict=True
                )
                if meta.get("parent_table_id")
            ]
            assert child_hits and all(
                "Region: North" in text and "| Product | USD |" in text for text in child_hits
            )
            assert sum("417" in text for text in nested_hits["documents"][0]) == 1
            top = search({**nested_query, "k": 1})["documents"][0][0]
            assert "417" in top and "Region: North" in top
            client.post(
                "/api/v1/retrieval/process/file", headers=owner, json={"file_id": nested_id}
            ).raise_for_status()
            assert set(search(nested_query)["ids"][0]) == set(nested_hits["ids"][0])
            assert client.delete(file_url, headers=owner).is_success
            assert client.get(file_url + "/charts", headers=owner).status_code == 404
            # Kiểm tra cả storage thật sau xóa, ACL API có thể che mất collection mồ côi.
            check = """
import sqlite3, sys
db = sqlite3.connect("file:/app/backend/data/vector_db/chroma.sqlite3?mode=ro", uri=True)
print(db.execute("select count(*) from collections where name=?", ("file-" + sys.argv[1],)).fetchone()[0])
print(db.execute("select count(*) from embedding_metadata where key='file_id' and string_value=?", (sys.argv[1],)).fetchone()[0])
"""
            assert run("exec", "-T", "webui", "python", "-c", check, file_id).splitlines() == [
                "0",
                "0",
            ]
        env["CHART_ENRICHMENT_ENABLED"] = "false"
        with httpx.Client(base_url=start(), timeout=180, trust_env=False) as client:
            disabled_id = upload(client, owner)
            url = f"/api/v1/files/{disabled_id}"
            assert client.get(url + "/charts", headers=owner).status_code == 404
            original = client.get(url + "/data/content", headers=owner).json()["content"]
            assert "Quarterly revenue" in original and "≈60.0%" not in original
    finally:
        run("down", "-v", "--remove-orphans")
