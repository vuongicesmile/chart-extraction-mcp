import asyncio
import secrets
from urllib.parse import unquote
from uuid import UUID

from starlette.requests import Request
from starlette.responses import JSONResponse

from app.services.enrichment import DocumentEnricher
from app.services.file_resolver import ChartError, ResolvedPDF


# Đầu vào: server và ChartService đã cấu hình. Đầu ra: đăng ký route HTTP nội bộ khi bật cờ.
def register_ingestion(mcp, service):
    # Route nội bộ nhận byte do backend đã kiểm quyền gửi. UUID chỉ dùng gắn nguồn;
    # endpoint không nhận path, URL hoặc cho phép đọc lại tài liệu bằng UUID.
    # Một worker tái sử dụng engine/cache cho mọi upload, không tạo pipeline embedding riêng.
    worker = DocumentEnricher(service)
    # Lấy khóa và giới hạn từ settings của ứng dụng, không nhận cấu hình bảo mật từ client.
    settings = service.settings
    # Giới hạn số body PDF giữ trong RAM đồng thời trước cả bước extraction.
    upload_slots = asyncio.Semaphore(settings.chart_concurrency)

    @mcp.custom_route("/ingestion/v1/files/{file_id:uuid}", methods=["POST"])
    # Đầu vào: POST byte PDF + Bearer service key. Đầu ra: JSON EnrichedDocument hoặc mã lỗi.
    # Ví dụ chunk_size=1500 tạo các nhóm hàng có context trong giới hạn ký tự này.
    async def enrich(request: Request):
        # Khóa riêng cho backend ingestion; UUID trong URL không tự cấp quyền đọc tài liệu.
        key = settings.chart_ingestion_key
        if (
            not key
            or not key.get_secret_value()
            or not secrets.compare_digest(
                request.headers.get("authorization", "").encode(),
                ("Bearer " + key.get_secret_value()).encode(),
            )
        ):
            return JSONResponse({"error": "Service authorization required."}, status_code=401)
        try:
            budget = int(request.query_params.get("chunk_size", "1500"))
            if not 1 <= budget <= 100_000:
                raise ValueError
        except ValueError:
            return JSONResponse({"error": "Invalid chart chunk size."}, status_code=400)
        # Giới hạn trước khi giữ body trong RAM; kể cả Transfer-Encoding: chunked.
        async with upload_slots:
            # Tích lũy body từng phần để có thể chặn sớm upload quá lớn.
            content = bytearray()
            # Đọc stream thay vì nạp toàn bộ request trước khi kiểm kích thước.
            async for part in request.stream():
                if len(content) + len(part) > settings.max_pdf_bytes:
                    return JSONResponse({"error": "PDF exceeds size limit."}, status_code=413)
                # Chỉ thêm phần đã qua kiểm tra max_pdf_bytes.
                content.extend(part)
            # Router đã validate UUID; giá trị dùng gắn nguồn chứ không tra file tùy ý.
            file_id: UUID = request.path_params["file_id"]
            # Giải mã tên UTF-8 do backend gửi; tên chỉ là metadata, không được dùng làm đường dẫn.
            filename = unquote(request.headers.get("x-pdf-name", "document.pdf"))
            document = ResolvedPDF(
                file_id, filename, bytes(content), f"/api/v1/files/{file_id}/content"
            )
            try:
                # Gọi batch extractor trực tiếp, không cần model gọi MCP tool.
                result = await worker.extract_all_charts(document, chunk_size=budget)
            except ChartError as error:
                return JSONResponse({"error": str(error)}, status_code=422)
        # Pydantic đổi UUID/tuple sang kiểu JSON, giữ trạng thái và cảnh báo cho backend.
        return JSONResponse(result.model_dump(mode="json"))
