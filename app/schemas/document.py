from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.chart import Box, ChartContext, Extraction


# Metadata vô hướng dùng được cả với Chroma. bbox trong block vẫn giữ tọa độ PDF gốc.
class DocumentBlock(BaseModel):
    # ID ổn định trong tài liệu để merge không chèn cùng một biểu đồ hai lần.
    block_id: str
    # Phân biệt chữ gốc và hình đã serialize; bảng có schema PDFTable riêng bên dưới.
    block_type: Literal["text", "chart"]
    # Trang nguồn bắt đầu từ 1, dùng để đối chiếu nội dung với PDF.
    page: int
    # Bốn tọa độ PDF (x0, y0, x1, y1), dùng xác định vùng và vị trí chèn.
    bbox: Box
    # Nội dung đầy đủ của block dùng đọc/tóm tắt toàn tài liệu.
    content: str
    # Chỉ nhận giá trị vô hướng để có thể đưa vào vector store; dict riêng cho mỗi block.
    metadata: dict[str, str | int | float | bool] = Field(default_factory=dict)
    # Các phần đã chia theo hàng, mỗi phần tự chứa ngữ cảnh; downstream phải giữ nguyên.
    chunks: list[str] = Field(default_factory=list)


class PDFTable(BaseModel):
    # Ma trận chữ theo ô, kể cả số có số 0 đầu hoặc đơn vị. Index được quyền lặp header,
    # còn bản toàn văn của WebUI chỉ cần một bản cho cả bảng.
    # ID theo trang và thứ tự bảng, ví dụ p2-table-1; không phải ID toàn cục giữa các file.
    table_id: str
    # Trang nguồn bắt đầu từ 1, dùng để đối chiếu nội dung với PDF.
    page: int
    # Bốn tọa độ PDF (x0, y0, x1, y1), dùng xác định vùng và vị trí chèn.
    bbox: Box
    # Context giữ chữ nguyên văn quanh bảng để mỗi chunk có điều kiện và đơn vị.
    context: ChartContext = Field(default_factory=ChartContext)
    # Trang thật chứa tên cột, có thể khác page khi bảng nối sang trang kế tiếp.
    header_page: int
    # Tên cột theo thứ tự trái sang phải, được lặp trong từng chunk.
    headers: list[str]
    # Giữ chữ từng ô: ví dụ "001" hoặc "26.75" không bị ép kiểu làm mất biểu diễn.
    rows: list[list[str]]

    # Ma trận nguyên văn dùng khớp loader; rows loại chữ bảng con sau khi liên kết chắc chắn.
    source_rows: list[list[str]] | None = None
    # Quan hệ trong cùng file/trang, chỉ tạo khi bbox con nằm trong đúng một ô dữ liệu cha.
    parent_table_id: str | None = None
    # Chỉ số hàng dữ liệu/cột bắt đầu từ 0, không tính hàng header.
    parent_cell: tuple[int, int] | None = None
    # Đường dẫn từ gốc đến bảng này giúp truy vết nhiều tầng, không coi ID là quyền truy cập.
    table_path: list[str] = Field(default_factory=list)
    # Ngữ cảnh các hàng tổ tiên được lặp vào text embedding, không chỉ lưu metadata.
    parent_context: str = ""


# Báo riêng phần quét và phần đọc được để giới hạn hoặc lỗi không biến thành kết quả đầy đủ.
class EnrichedDocument(BaseModel):
    # UUID do backend đã kiểm quyền cung cấp, liên kết manifest với vòng đời file.
    file_id: UUID
    # Phiên bản enrichment tham gia fingerprint để có thể re-index có kiểm soát.
    version: str
    # Tổng số trang PDF, dùng đối chiếu với số trang thực sự xử lý.
    total_pages: int
    # Chỉ tăng sau khi đã nhận kết quả quét trang, không giả định mọi trang đều thành công.
    processed_pages: int = 0
    # Đếm cả ứng viên chưa đọc được để giới hạn chart không che mất coverage.
    total_detected_charts: int = 0
    # Đổi thành False khi có giới hạn, lỗi hoặc hình chưa đọc đầy đủ.
    complete: bool = True
    # Danh sách cảnh báo riêng từng tài liệu, tránh chia sẻ mutable default.
    warnings: list[str] = Field(default_factory=list)
    # Bảng có ô và context được adapter WebUI chuyển thành chunk theo hàng.
    tables: list[PDFTable] = Field(default_factory=list)
    # Manifest giữ tất cả kết quả hình để truy xuất toàn file, không phụ thuộc Top-K.
    charts: list[Extraction] = Field(default_factory=list)
    # Chữ và hình đã merge theo trang; adapter đối chiếu tiếp với chữ của loader.
    blocks: list[DocumentBlock] = Field(default_factory=list)
    # Đếm kết quả tái sử dụng để đo lợi ích cache khi re-index.
    cache_hits: int = 0
    # Theo dõi số lần dùng OCR/Vision, không đưa dữ liệu nhạy cảm vào log.
    fallback_counts: dict[str, int] = Field(default_factory=lambda: {"ocr": 0, "vision": 0})
    # Đếm mọi hình không có status ok, bao gồm partial/unsupported/unreadable.
    failed_charts: int = 0
    # Thời gian toàn lượt enrichment tính bằng mili giây để đo hiệu năng.
    duration_ms: float = 0

    def incomplete(self, reason: str) -> None:
        # Giữ thứ tự cảnh báo để manifest có thể dùng lại khi kiểm tra tài liệu.
        # Một lỗi cũng phải làm báo cáo thể hiện chưa đầy đủ.
        self.complete = False
        # Giữ nguyên lý do để UI hoặc người vận hành biết phần nào còn thiếu.
        self.warnings.append(reason)
