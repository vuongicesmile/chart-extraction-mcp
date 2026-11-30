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
    # Cùng một nhãn năm có thể có nhiều cột, mỗi cột thuộc một chuỗi khác nhau.
    series: str | None = None
    value: float | None = None
    color_hex: str | None = None
    evidence: Literal["label", "axis_estimate", "sector_estimate", "vision", "unreadable"]


class ChartData(BaseModel):
    chart_type: Literal["bar", "pie"] | None = None
    largest_slice: str | None = None
    status: Literal["ok", "partial", "unreadable", "unsupported"]
    method: Literal["vector", "ocr", "vision", "none"]
    title: str | None = None
    x_axis: str | None = None
    y_axis: str | None = None
    unit: str | None = None
    values: list[DataPoint] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    def display_values(self) -> list[str]:
        suffix = "%" if self.unit == "%" else f" {self.unit}" if self.unit else ""
        rows = []
        for point in self.values:
            # Giữ tên chuỗi trong dòng gửi model để các cột chung nhãn không bị nhập làm một.
            label = f"{point.label} ({point.series})" if point.series else point.label
            if point.value is None:
                rows.append(f"{label}: ?")
                continue
            estimate = "≈" if point.evidence in ("axis_estimate", "sector_estimate") else ""
            rows.append(f"{label}: {estimate}{point.value:.12g}{suffix}")
        return rows


class Extraction(BaseModel):
    chart_id: str
    question: str
    source: Source
    context: ChartContext
    chart: ChartData
    display_values: list[str]
    cached: bool


class ChartSource(BaseModel):
    chart_id: str
    source: Source
    context: ChartContext
