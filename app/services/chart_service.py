from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock
from time import perf_counter
from uuid import UUID

import httpx

from app.schemas.chart import Box, ChartData, ChartList, ChartSource, Extraction, Source
from app.services.cache import ChartCache
from app.services.chart_detector import DetectedChart, detect
from app.services.chart_extractor import read_bars, read_raster, read_vision
from app.services.file_resolver import ChartError, FileResolver, ResolvedPDF
from app.services.pdf_parser import TextLine, open_pdf, page_at, render, text_lines
from app.services.pie_chart import read_pie
from app.settings import Settings

CHART_ID = re.compile(r"p([1-9]\d{0,6})-[a-f0-9]{16}")
# Thay đổi — Nhận số hình từ lời hỏi và caption để phân biệt số hình với số trang.
# Đầu vào — "Hình 6" hoặc "Chart #6". Đầu ra — Nhóm bắt "6", bỏ qua số dạng "6.1".
CHART_NUMBER = re.compile(
    r"\b(?:chart|fig(?:ure)?\.?|biểu\s+đồ|hình)\s*(?:số\s*|#\s*)?([1-9][0-9]{0,8})\b(?!\.\d)",
    re.IGNORECASE,
)
# Tăng phiên bản vì cách đọc cột ghép và OCR đã thay đổi. Khóa mới bỏ qua kết quả cũ.
EXTRACTOR_VERSION = "7"
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LocatedChart:
    chart: DetectedChart
    lines: list[TextLine]


# Truyền cờ Vision để danh sách giữ đúng các ứng viên có thể đọc dự phòng.
# Đầu vào — PDF, trang bắt đầu, giới hạn và cờ Vision. Đầu ra — ChartList có next_page.
def scan(document: ResolvedPDF, start: int, limit: int, vision_enabled: bool) -> ChartList:
    with open_pdf(document.content) as pdf:
        page_at(pdf, start)
        last = min(pdf.page_count, start + limit - 1)
        charts = []
        for number in range(start, last + 1):
            page = page_at(pdf, number)
            charts.extend(detect(page, text_lines(page), vision_enabled))
        return ChartList(
            file_id=document.file_id,
            source_file=document.filename,
            total_pages=pdf.page_count,
            next_page=last + 1 if last < pdf.page_count else None,
            charts=[chart.reference for chart in charts],
        )


# Dùng cùng cờ với bước liệt kê để mã ứng viên được phân giải nhất quán khi trích xuất.
# Đầu vào — PDF, trang, mã vùng tùy chọn và cờ Vision. Đầu ra — Vùng đã chọn và chữ trên trang.
def locate(
    document: ResolvedPDF, number: int, chart_id: str | None, vision_enabled: bool
) -> LocatedChart:
    with open_pdf(document.content) as pdf:
        page = page_at(pdf, number)
        lines = text_lines(page)
        charts = detect(page, lines, vision_enabled)
        # Ghi số vùng để phân biệt trang không có hình với trang có nhiều hình cần chart_id.
        logger.info(
            "chart.scan: PyMuPDF quét trang %d, tìm thấy %d vùng biểu đồ.", number, len(charts)
        )
        if chart_id is not None:
            charts = [chart for chart in charts if chart.reference.chart_id == chart_id]
        if not charts:
            raise ChartError(
                "No matching chart on this page. Use list_document_charts to locate it."
            )
        if len(charts) != 1:
            raise ChartError(
                "Multiple charts on this page. Use list_document_charts and pass chart_id."
            )
        chart = charts[0]
        return LocatedChart(chart, lines)


# Thay đổi — Tìm theo số chú thích để câu hỏi không cần trang PDF.
# Đầu vào — PDF đã xác thực và ordinal=6. Đầu ra — LocatedChart của Hình 6, ví dụ trang 7.
def locate_number(
    document: ResolvedPDF, ordinal: int, limit: int, vision_enabled: bool
) -> LocatedChart:
    seen = 0
    positional_match = None
    with open_pdf(document.content) as pdf:
        # Giới hạn lượt quét vì việc phát hiện ảnh trên từng trang tốn thời gian.
        last = min(pdf.page_count, limit)
        for number in range(1, last + 1):
            page = page_at(pdf, number)
            lines = text_lines(page)
            # detect() dùng trang PDF và dòng chữ để trả vùng, loại và chú thích từng biểu đồ.
            charts = detect(page, lines, vision_enabled)
            # Số vùng và số dòng chữ giúp phân biệt lỗi tìm biểu đồ với lỗi đọc nội dung.
            logger.info(
                "chart.scan: PyMuPDF quét trang %d, tìm thấy %d vùng biểu đồ.", number, len(charts)
            )
            logger.debug("chart.scan: Trích %d dòng chữ PDF ở trang %d.", len(lines), number)
            for chart in charts:
                # Ghi cả thứ tự và số in để thấy hai giá trị có thể chênh nhau.
                seen += 1
                caption = CHART_NUMBER.match(chart.context.caption or "")
                logger.debug(
                    "chart.match: Xét %s, thứ tự %d, số trong chú thích %s.",
                    chart.reference.chart_id,
                    seen,
                    caption[1] if caption else "không có",
                )
                if caption and int(caption[1]) == ordinal:
                    # Caption khớp là bằng chứng trực tiếp, nên dừng quét và trả đúng vùng.
                    logger.info(
                        "chart.match: Chú thích Hình %d khớp yêu cầu ở trang %d.", ordinal, number
                    )
                    return LocatedChart(chart, lines)
                if seen == ordinal:
                    # Giữ ứng viên theo vị trí trong lúc quét tiếp tìm số in khớp.
                    positional_match = LocatedChart(chart, lines)
        # Dùng vị trí làm dự phòng vì một số PDF thiếu số chú thích. Số in sẵn được ưu tiên.
        if positional_match is not None and not CHART_NUMBER.match(
            positional_match.chart.context.caption or ""
        ):
            logger.info(
                "chart.match: Không khớp chú thích. Chọn biểu đồ thứ %d theo thứ tự PDF, ở trang %d.",
                ordinal,
                positional_match.chart.reference.page,
            )
            return positional_match
        if last < pdf.page_count:
            # Nhắc gửi số trang khi còn phần PDF chưa quét để model có đường thử tiếp.
            raise ChartError(
                f"Chart {ordinal} was not detected in the first {last} PDF pages. "
                "Provide its PDF page number or use list_document_charts to scan further."
            )
    raise ChartError(
        f"Chart {ordinal} was not detected. Check the chart number or provide its page."
    )


def render_chart(document: ResolvedPDF, number: int, bbox: Box) -> bytes:
    with open_pdf(document.content) as pdf:
        return render(page_at(pdf, number), bbox)


# Keep the lock inside the worker so disconnects cannot leave MuPDF running concurrently.
_pdf_lock = Lock()


def pdf_call(operation, *args):
    with _pdf_lock:
        return operation(*args)


class ChartService:
    def __init__(self, settings: Settings, http: httpx.AsyncClient):
        self.settings = settings
        self.http = http
        self.files = FileResolver(settings, http)
        self.cache = ChartCache(settings.cache_path, settings.cache_ttl_hours)
        self.cache_locks = [asyncio.Lock() for _ in range(32)]
        # Đầu vào — URL, khóa và model. Đầu ra — True khi có đủ ba giá trị để gọi Vision.
        self.vision_enabled = bool(
            settings.vision_base_url and settings.vision_api_key and settings.vision_model
        )

    async def list(self, file_id: UUID, start: int, authorization: str) -> ChartList:
        document = await self.files.resolve(file_id, authorization)
        # Dùng cùng quy tắc phát hiện với extract để chart_id đã liệt kê mở lại được.
        return await asyncio.to_thread(
            pdf_call, scan, document, start, self.settings.max_pages_per_scan, self.vision_enabled
        )

    @staticmethod
    def chart_page(page: int | None, chart_id: str | None) -> int:
        if chart_id is not None:
            match = CHART_ID.fullmatch(chart_id)
            if match is None:
                raise ChartError("Use a chart_id returned by list_document_charts.")
            chart_page = int(match[1])
            if page is not None and page != chart_page:
                raise ChartError("page_number does not match chart_id.")
            return chart_page
        if page is None:
            raise ChartError("Provide page_number or a chart_id from list_document_charts.")
        return page

    @staticmethod
    def source(document: ResolvedPDF, chart: DetectedChart) -> Source:
        reference = chart.reference
        return Source(
            file_id=document.file_id,
            source_file=document.filename,
            page=reference.page,
            bbox=reference.bbox,
            url=f"{document.url}#page={reference.page}",
        )

    async def get_source(self, file_id: UUID, chart_id: str, authorization: str) -> ChartSource:
        document = await self.files.resolve(file_id, authorization)
        page = self.chart_page(None, chart_id)
        # Truyền cùng cờ Vision để mã ứng viên vẫn dẫn tới đúng trang và tọa độ nguồn.
        result = await asyncio.to_thread(
            pdf_call, locate, document, page, chart_id, self.vision_enabled
        )
        return ChartSource(
            chart_id=chart_id,
            source=self.source(document, result.chart),
            context=result.chart.context,
        )

    # Thay đổi — Cho phép đọc hình bằng metadata chat khi model chỉ biết số hình.
    # Đầu vào — UUID hoặc ID chat/tin nhắn, số hình/trang tùy chọn. Đầu ra — Extraction.
    async def extract(
        self,
        file_id: UUID | None,
        question: str,
        page_number: int | None,
        chart_id: str | None,
        authorization: str,
        *,
        chart_number: int | None = None,
        chat_id: str = "",
        message_id: str = "",
    ) -> Extraction:
        # Đo thời gian toàn lượt để so sánh hit cache và xử lý OCR trong log.
        started = perf_counter()
        logger.info(
            "chart.extract: Bắt đầu đọc PDF từ %s. Vision LLM: %s.",
            "tệp đính kèm trong chat" if file_id is None else "mã tệp được chỉ định",
            "bật" if self.vision_enabled else "tắt",
        )
        # Tìm UUID đính kèm nếu cần, rồi kiểm tra quyền tải PDF gốc trước khi đọc cache.
        if file_id is None:
            file_id = await self.files.attachment(chat_id, message_id, authorization)
        document = await self.files.resolve(file_id, authorization)
        logger.info("chart.pdf: Open WebUI cho phép đọc PDF gốc (%d byte).", len(document.content))
        # Ưu tiên đối số có cấu trúc. Câu "Chart 2" vẫn suy ra 2 khi đối số bị bỏ trống.
        mention = CHART_NUMBER.search(question)
        ordinal = chart_number or (int(mention[1]) if mention else None)
        if page_number is not None or chart_id is not None:
            # Mã vùng hoặc trang đã chỉ định giảm số trang cần quét.
            page = self.chart_page(page_number, chart_id)
            logger.info(
                "chart.locate: Tìm trên trang %d theo %s.",
                page,
                "mã biểu đồ" if chart_id else "số trang đã chỉ định",
            )
            result = await asyncio.to_thread(
                pdf_call, locate, document, page, chart_id, self.vision_enabled
            )
        else:
            # Số 1 là điểm bắt đầu cho câu hỏi chung khi người dùng chỉ đính kèm một hình.
            ordinal = ordinal or 1
            logger.info(
                "chart.locate: Tìm Hình %d, quét tối đa %d trang đầu.",
                ordinal,
                self.settings.max_pages_per_scan,
            )
            # locate_number() trả biểu đồ khớp và các dòng chữ trên trang của nó.
            result = await asyncio.to_thread(
                pdf_call,
                locate_number,
                document,
                ordinal,
                self.settings.max_pages_per_scan,
                self.vision_enabled,
            )
            page = result.chart.reference.page
        chart = result.chart
        caption_number = CHART_NUMBER.match(chart.context.caption or "")
        # Model có thể nhầm số hình với số trang, nên kiểm tra lại trước khi đọc hoặc tra cache.
        if ordinal is not None and caption_number and int(caption_number[1]) != ordinal:
            raise ChartError(
                f"The selected chart is numbered {caption_number[1]}, not {ordinal}. "
                "Remove page_number and chart_id to search by chart_number."
            )
        # MCP đã kiểm quyền và chọn đúng hình. Dùng cùng bộ đọc với luồng upload.
        return await self.extract_detected_chart(
            document,
            chart,
            result.lines,
            file_hash=hashlib.sha256(document.content).hexdigest(),
            crop=lambda: render_chart(document, page, chart.reference.bbox),
            vision_enabled=self.vision_enabled,
            question=question,
            log_values=self.settings.chart_log_values,
            started=started,
        )

    async def extract_detected_chart(
        self,
        document: ResolvedPDF,
        chart: DetectedChart,
        lines: list[TextLine],
        *,
        file_hash: str,
        crop: Callable[[], bytes],
        vision_enabled: bool,
        question: str = "",
        log_values: bool = False,
        started: float | None = None,
        fallback_counts: dict[str, int] | None = None,
    ) -> Extraction:
        # Vùng đã phát hiện + hàm cắt lười → số liệu có nguồn. Cache hit không render ảnh.
        # Batch truyền hàm cắt trên PDF đang mở, tránh đọc lại tệp cho từng hình.
        started = perf_counter() if started is None else started
        page = chart.reference.page
        reference = chart.reference
        # Ghi vùng và kiểu hình học để biết vì sao request vào nhánh vector hoặc OCR.
        logger.info(
            "chart.region: Chọn %s ở trang %d, loại %s, tọa độ PDF %s. "
            "Tìm được %d cột và %d lát tròn từ vector.",
            reference.chart_id,
            page,
            reference.kind,
            reference.bbox,
            len(chart.bars),
            len(chart.sectors),
        )
        # Caption có thể chứa dữ liệu tài liệu; chỉ ghi khi người vận hành bật cờ riêng.
        if log_values:
            logger.info("chart.caption: %s | Chú thích %r.", reference.chart_id, reference.caption)
        # Cùng mã vùng có thể xuất hiện trong hai PDF khác nhau, nên cache cần hash byte gốc.
        fingerprint = (
            EXTRACTOR_VERSION,
            file_hash,
            chart.reference.chart_id,
            self.settings.ocr_language,
            str(self.settings.vision_base_url) if vision_enabled else "",
            self.settings.vision_model if vision_enabled else "",
            self.settings.vision_max_tokens if vision_enabled else None,
        )
        key = hashlib.sha256(repr(fingerprint).encode()).hexdigest()
        lock = self.cache_locks[int(key[:2], 16) % len(self.cache_locks)]
        # Khi debug, cố ý tạo cache miss để chạy đủ các bước trích xuất và không ghi SQLite.
        # Đầu vào — chart_cache_enabled=False. Đầu ra — data=None trước bước đọc, cached=false.
        cache_enabled = self.settings.chart_cache_enabled
        async with lock:
            data = await asyncio.to_thread(self.cache.read, key) if cache_enabled else None
            cached = data is not None
            if cache_enabled:
                logger.info(
                    "chart.cache: %s | %s",
                    reference.chart_id,
                    "Dùng kết quả đã lưu, bỏ qua trích xuất lại."
                    if cached
                    else "Chưa có kết quả đã lưu, bắt đầu trích xuất.",
                )
            else:
                logger.info(
                    "chart.cache: %s | Cache đang tắt, chạy trích xuất lại.", reference.chart_id
                )
            if data is None:
                # Dùng hình học vector trước để đọc tỷ lệ từ PDF mà không cần OCR hay gửi ảnh.
                # Đầu vào — Sector hoặc hộp cột có chữ. Đầu ra — ChartData với phương pháp đọc.
                if chart.sectors:
                    data = read_pie(chart.sectors)
                elif chart.bars:
                    data = read_bars(chart, lines, log_values=log_values)
                else:
                    data = ChartData(
                        status="unreadable",
                        method="none",
                        warnings=["No readable vector geometry."],
                    )
                if data.status != "ok" and (vision_enabled or not chart.bars):
                    # Chỉ render vùng biểu đồ để OCR/Vision tập trung đúng dữ liệu nguồn.
                    logger.info(
                        "chart.crop: %s | PyMuPDF cắt ảnh từ vùng biểu đồ ở trang %d.",
                        reference.chart_id,
                        page,
                    )
                    png = await asyncio.to_thread(
                        pdf_call,
                        crop,
                    )
                    # Thử OCR cho ảnh cột hoặc ứng viên vì hình học ở ảnh cắt có thể rõ hơn.
                    if not chart.bars and chart.reference.kind in ("bar", "candidate"):
                        # Với biểu đồ dạng ảnh, read_raster() nhận PNG và trả ChartData.
                        if fallback_counts is not None:
                            fallback_counts["ocr"] += 1
                        data = await asyncio.to_thread(
                            read_raster,
                            chart,
                            png,
                            self.settings.ocr_language,
                            log_values=log_values,
                        )
                    # Vision hiện trả nhãn đơn; giữ dữ liệu cột nhóm để tránh mất tên chuỗi.
                    # Đầu vào — Kết quả thiếu dữ liệu và cờ Vision. Đầu ra — Kết quả dự phòng nếu phù hợp.
                    if (
                        data.status not in ("ok", "unsupported")
                        and vision_enabled
                        and not any(point.series for point in data.values)
                    ):
                        logger.info(
                            "chart.vision: %s | Chuyển sang Vision LLM vì thiếu dữ liệu.",
                            reference.chart_id,
                        )
                        if fallback_counts is not None:
                            fallback_counts["vision"] += 1
                        fallback = await read_vision(self.settings, png, self.http)
                        known = {
                            point.label.casefold(): point.value
                            for point in data.values
                            if point.evidence == "label"
                        }
                        guessed = {point.label.casefold(): point.value for point in fallback.values}
                        conflicts = known and any(
                            guessed.get(key) != value for key, value in known.items()
                        )
                        # Giữ số đã đọc từ nhãn nếu Vision đưa kết quả mâu thuẫn.
                        if conflicts and fallback.status == "ok":
                            data.warnings.append(
                                "Vision disagreed with printed labels; kept the original values."
                            )
                        elif data.status != "partial" or fallback.status == "ok":
                            data = fallback
                # Allow retrying transient provider errors and unreadable inputs.
                # Giữ quy tắc tắt cả đọc lẫn ghi khi debug để mọi lượt độc lập.
                if cache_enabled and data.status in ("ok", "partial", "unsupported"):
                    await asyncio.to_thread(self.cache.write, key, data)
        # Ghi phương pháp, số mục và thời gian để xác nhận từng lần chạy có đủ số liệu.
        logger.info(
            "chart.result: %s | Trang %d, phương pháp %s, trạng thái %s. Trả %d mục sau %.0f ms.",
            reference.chart_id,
            page,
            data.method,
            data.status,
            len(data.values),
            (perf_counter() - started) * 1000,
        )
        # Ghi nhãn, chuỗi và evidence khi được phép để truy ngược nguồn từng giá trị.
        if log_values:
            for point in data.values:
                logger.info(
                    "chart.point: %s | Nhãn %r, chuỗi %r, giá trị %s, đơn vị %r, nguồn giá trị %s.",
                    reference.chart_id,
                    point.label,
                    point.series,
                    point.value,
                    data.unit,
                    point.evidence,
                )
        # Đóng gói dữ liệu, nguồn và dòng hiển thị thành JSON trả về cho MCP.
        return Extraction(
            chart_id=chart.reference.chart_id,
            question=question,
            source=self.source(document, chart),
            context=chart.context,
            chart=data,
            # Dòng hiển thị có sẵn giữ nguyên đơn vị và tên chuỗi khi model diễn đạt lại.
            display_values=data.display_values(),
            cached=cached,
        )
