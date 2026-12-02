import asyncio
import hashlib
import logging
from functools import partial
from time import perf_counter

from app.schemas.chart import ChartData, ChartReference, Extraction
from app.schemas.document import DocumentBlock, EnrichedDocument
from app.services.chart_detector import DetectedChart, detect
from app.services.chart_service import CHART_NUMBER, ChartService, pdf_call
from app.services.context_linker import context_for
from app.services.document_content import ENRICHMENT_VERSION, chart_block, merge_page_content
from app.services.file_resolver import ChartError, ResolvedPDF
from app.services.pdf_parser import open_pdf, page_at, render, text_lines
from app.services.pdf_tables import read_tables

log = logging.getLogger(__name__)


def inspect_page(pdf, number, vision, table_tails):
    # Tách text gốc (đủ độ dài) khỏi dòng rút gọn dùng nhận diện. Không bỏ chữ chồng lên hình.
    page = page_at(pdf, number)
    text = [
        DocumentBlock(
            block_id=f"p{number}-text-{i}",
            block_type="text",
            page=number,
            bbox=tuple(row[:4]),
            content=row[4],
            metadata={"page_number": number},
        )
        for i, row in enumerate(page.get_text("blocks", sort=False))
        if row[6] == 0 and row[4].strip()
    ]
    warnings = []
    tables = []
    try:
        drawings = page.get_drawings()
    except Exception as error:
        return (
            text,
            [],
            [],
            [],
            tables,
            [f"Page {number}: graphics failed ({type(error).__name__})."],
        )
    try:
        tables = read_tables(page, drawings, warnings, table_tails)
    except Exception as error:
        # Lỗi riêng ở detector bảng không được bỏ qua chart hoặc chữ trên cùng trang.
        warnings.append(f"Page {number}: table detection failed ({type(error).__name__}).")
    try:
        lines = text_lines(page)
        images = page.get_image_info()
        charts = detect(page, lines, vision, drawings=drawings, images=images)
        # Bộ phát hiện có giới hạn ảnh/nét vẽ, nên trang quá phức tạp phải báo coverage chưa đủ.
        if len(images) > 24 or len(drawings) > 4000:
            warnings.append(f"Page {number}: detector graphics limit reached.")
    except Exception as error:
        # Lỗi hình học không xóa chữ đã đọc trên cùng trang.
        return (
            text,
            [],
            [],
            [],
            tables,
            [*warnings, f"Page {number}: detection failed ({type(error).__name__})."],
        )
    # Caption đánh số chưa khớp hình học vẫn giữ nguồn rõ ràng, ví dụ biểu đồ đường.
    # Bbox lúc này là bbox caption, không đoán vùng vẽ hoặc tên loại biểu đồ.
    unmatched = []
    for line in lines:
        if CHART_NUMBER.match(line.text) and not any(
            c.context.caption == line.text for c in charts
        ):
            suffix = hashlib.sha256(repr((line.box, line.text)).encode()).hexdigest()[:16]
            ref = ChartReference(
                chart_id=f"p{number}-caption-{suffix}",
                page=number,
                bbox=line.box,
                kind="candidate",
                caption=line.text,
            )
            context = context_for(line.box, lines).model_copy(update={"caption": line.text})
            unmatched.append(DetectedChart(ref, line.box, (), context, ()))
    return text, lines, charts, unmatched, tables, warnings


def crop_on_page(pdf, number, box):
    # Chỉ điểm gọi đã giữ pdf_call được truy cập đối tượng MuPDF đang mở.
    return render(page_at(pdf, number), box)


class DocumentEnricher:
    def __init__(self, engine: ChartService):
        self.engine = engine
        # Một semaphore chung cho mọi upload trong process, từng tài liệu xử lý tuần tự.
        self.slots = asyncio.Semaphore(engine.settings.chart_concurrency)

    async def extract_all_charts(
        self,
        document: ResolvedPDF,
        *,
        start_page: int = 1,
        end_page: int | None = None,
        chunk_size: int = 1500,
    ) -> EnrichedDocument:
        # Giới hạn cả người gọi Python trực tiếp và request HTTP.
        async with self.slots:
            return await self._extract(document, start_page, end_page, chunk_size)

    async def _extract(self, document, start_page, end_page, chunk_size) -> EnrichedDocument:
        settings = self.engine.settings
        if len(document.content) > settings.max_pdf_bytes:
            raise ChartError("PDF exceeds configured size limit.")
        started = perf_counter()
        fingerprint = hashlib.sha256(document.content).hexdigest()
        vision = settings.chart_vision_fallback_enabled and self.engine.vision_enabled
        pdf = await asyncio.to_thread(pdf_call, open_pdf, document.content)
        try:
            total = await asyncio.to_thread(pdf_call, lambda: pdf.page_count)
            if not 1 <= start_page <= total or (end_page is not None and end_page < start_page):
                raise ChartError("Invalid page range.")
            last = min(total, end_page or total, start_page + settings.chart_max_pages - 1)
            result = EnrichedDocument(
                file_id=document.file_id, version=ENRICHMENT_VERSION, total_pages=total
            )
            if start_page != 1 or last != total:
                result.incomplete(
                    f"Only pages {start_page}–{last} of {total} requested or allowed."
                )
            # Không dùng lại header giữa hai file hoặc giữa hai lượt scan riêng.
            table_tails = []
            for number in range(start_page, last + 1):
                try:
                    text, lines, charts, unmatched, tables, warnings = await asyncio.to_thread(
                        pdf_call, inspect_page, pdf, number, vision, table_tails
                    )
                except Exception as error:
                    result.incomplete(f"Page {number}: scan failed ({type(error).__name__}).")
                    continue
                result.tables.extend(tables)
                result.processed_pages += 1
                for warning in warnings:
                    result.incomplete(warning)
                blocks = []
                candidates = sorted(
                    [*charts, *unmatched], key=lambda c: (c.reference.bbox[1], c.reference.bbox[0])
                )
                result.total_detected_charts += len(candidates)
                for chart in candidates[: max(0, settings.chart_max_charts - len(result.charts))]:
                    ref = chart.reference
                    data = None
                    if ref.kind == "candidate" and "-caption-" in ref.chart_id:
                        data = ChartData(
                            status="unsupported",
                            method="none",
                            warnings=[
                                "Only a numbered caption was located; bbox refers to the caption."
                            ],
                        )
                    else:
                        try:
                            item = await self.engine.extract_detected_chart(
                                document,
                                chart,
                                lines,
                                file_hash=fingerprint,
                                crop=partial(crop_on_page, pdf, number, ref.bbox),
                                vision_enabled=vision,
                                fallback_counts=result.fallback_counts,
                            )
                        except Exception as error:
                            # Một hình lỗi vẫn có vị trí/placeholder trong manifest và các hình sau vẫn chạy.
                            data = ChartData(
                                status="unreadable",
                                method="none",
                                warnings=[f"Extraction failed ({type(error).__name__})."],
                            )
                    if data is not None:
                        item = Extraction(
                            chart_id=ref.chart_id,
                            question="",
                            source=self.engine.source(document, chart),
                            context=chart.context,
                            chart=data,
                            display_values=[],
                            cached=False,
                        )
                    if item.chart.status != "ok":
                        result.failed_charts += 1
                        result.incomplete(f"{ref.chart_id}: {item.chart.status}.")
                    result.cache_hits += int(item.cached)
                    result.charts.append(item)
                    blocks.append(chart_block(item, chunk_size))
                for block in text:
                    block.metadata.update(file_id=str(document.file_id), content_type="text")
                result.blocks.extend(merge_page_content(text, blocks))
            if result.total_detected_charts > len(result.charts):
                result.incomplete(
                    f"Chart limit: extracted {len(result.charts)} of {result.total_detected_charts} detected candidates."
                )
            result.duration_ms = round((perf_counter() - started) * 1000, 2)
            log.info(
                "enrichment pages=%d charts=%d cache_hits=%d ocr=%d vision=%d incomplete_charts=%d duration_ms=%s",
                result.processed_pages,
                result.total_detected_charts,
                result.cache_hits,
                result.fallback_counts["ocr"],
                result.fallback_counts["vision"],
                result.failed_charts,
                result.duration_ms,
            )
            return result
        finally:
            await asyncio.to_thread(pdf_call, pdf.close)
