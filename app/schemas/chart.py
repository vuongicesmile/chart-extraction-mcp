from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

Box = tuple[float, float, float, float]


class Source(BaseModel):
    file_id: UUID
    source_file: str
    page: int
    bbox: Box
    url: str


class ChartContext(BaseModel):
    heading: str | None = None
    caption: str | None = None
    before: str | None = None
    after: str | None = None


class ChartReference(BaseModel):
    chart_id: str
    page: int
    bbox: Box
    # Thay đổi — Cho phép kind="pie" để danh sách biểu đồ giữ được loại hình tròn đã nhận diện.
    # Đầu vào — Bộ phát hiện trả "pie". Đầu ra — JSON danh sách có {"kind": "pie"}.
    kind: Literal["bar", "pie", "candidate"]
    caption: str | None = None


class ChartList(BaseModel):
    file_id: UUID
    source_file: str
    total_pages: int
    next_page: int | None
    charts: list[ChartReference]


class DataPoint(BaseModel):
    label: str
    value: float | None = None
    # Thay đổi — Lưu mã màu gốc để đối chiếu các lát có tên màu gần giống nhau.
    # Đầu vào — Bộ đọc lát trả "#3169c3" hoặc None. Đầu ra — Mã hex hoặc null trong JSON.
    color_hex: str | None = None
    # Thay đổi — Thêm sector_estimate để phân biệt tỷ lệ đo theo góc với số in trên biểu đồ.
    # Đầu vào — Lát 216° cho value=60.0. Đầu ra — evidence="sector_estimate" cho tỷ lệ ước lượng.
    evidence: Literal["label", "axis_estimate", "sector_estimate", "vision", "unreadable"]


class ChartData(BaseModel):
    # Thay đổi — Lưu loại đã trích xuất để model chọn cách diễn giải dữ liệu.
    # Đầu vào — Bộ đọc trả "bar", "pie" hoặc None. Đầu ra — chart_type tương ứng hoặc null.
    chart_type: Literal["bar", "pie"] | None = None
    # Thay đổi — Trả nhãn lát lớn nhất để model có thể đọc kết luận đã kiểm tra.
    # Đầu vào — "blue" nếu có lát trội, None khi đồng hạng hoặc chưa xác định.
    # Đầu ra — largest_slice="blue" hoặc null trong JSON.
    largest_slice: str | None = None
    status: Literal["ok", "partial", "unreadable", "unsupported"]
    method: Literal["vector", "ocr", "vision", "none"]
    title: str | None = None
    x_axis: str | None = None
    y_axis: str | None = None
    unit: str | None = None
    values: list[DataPoint] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class Extraction(BaseModel):
    chart_id: str
    question: str
    source: Source
    context: ChartContext
    chart: ChartData
    cached: bool


class ChartSource(BaseModel):
    chart_id: str
    source: Source
    context: ChartContext
