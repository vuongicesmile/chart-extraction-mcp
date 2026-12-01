import asyncio
import secrets
from urllib.parse import unquote
from uuid import UUID

from starlette.requests import Request
from starlette.responses import JSONResponse

from app.services.enrichment import DocumentEnricher
from app.services.file_resolver import ChartError, ResolvedPDF


def register_ingestion(mcp, service):
    # Route nội bộ nhận byte do backend đã kiểm quyền gửi. UUID chỉ dùng gắn nguồn;
    # endpoint không nhận path, URL hoặc cho phép đọc lại tài liệu bằng UUID.
    worker = DocumentEnricher(service)
    settings = service.settings
    upload_slots = asyncio.Semaphore(settings.chart_concurrency)

    @mcp.custom_route("/ingestion/v1/files/{file_id:uuid}", methods=["POST"])
    async def enrich(request: Request):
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
            content = bytearray()
            async for part in request.stream():
                if len(content) + len(part) > settings.max_pdf_bytes:
                    return JSONResponse({"error": "PDF exceeds size limit."}, status_code=413)
                content.extend(part)
            file_id: UUID = request.path_params["file_id"]
            filename = unquote(request.headers.get("x-pdf-name", "document.pdf"))
            document = ResolvedPDF(
                file_id, filename, bytes(content), f"/api/v1/files/{file_id}/content"
            )
            try:
                result = await worker.extract_all_charts(document, chunk_size=budget)
            except ChartError as error:
                return JSONResponse({"error": str(error)}, status_code=422)
        return JSONResponse(result.model_dump(mode="json"))
