from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.chart import Box, ChartContext, Extraction


# Metadata vô hướng dùng được cả với Chroma. bbox trong block vẫn giữ tọa độ PDF gốc.
class DocumentBlock(BaseModel):
    block_id: str
    block_type: Literal["text", "chart"]
    page: int
    bbox: Box
    content: str
    metadata: dict[str, str | int | float | bool] = Field(default_factory=dict)
    chunks: list[str] = Field(default_factory=list)


class PDFTable(BaseModel):
    # Ma trận chữ theo ô, kể cả số có số 0 đầu hoặc đơn vị. Index được quyền lặp header,
    # còn bản toàn văn của WebUI chỉ cần một bản cho cả bảng.
    table_id: str
    page: int
    bbox: Box
    # Context giữ chữ nguyên văn quanh bảng để mỗi chunk có điều kiện và đơn vị.
    context: ChartContext = Field(default_factory=ChartContext)
    header_page: int
    headers: list[str]
    rows: list[list[str]]


# Báo riêng phần quét và phần đọc được để giới hạn hoặc lỗi không biến thành kết quả đầy đủ.
class EnrichedDocument(BaseModel):
    file_id: UUID
    version: str
    total_pages: int
    processed_pages: int = 0
    total_detected_charts: int = 0
    complete: bool = True
    warnings: list[str] = Field(default_factory=list)
    tables: list[PDFTable] = Field(default_factory=list)
    charts: list[Extraction] = Field(default_factory=list)
    blocks: list[DocumentBlock] = Field(default_factory=list)
    cache_hits: int = 0
    fallback_counts: dict[str, int] = Field(default_factory=lambda: {"ocr": 0, "vision": 0})
    failed_charts: int = 0
    duration_ms: float = 0

    def incomplete(self, reason: str) -> None:
        # Giữ thứ tự cảnh báo để manifest có thể dùng lại khi kiểm tra tài liệu.
        self.complete = False
        self.warnings.append(reason)
