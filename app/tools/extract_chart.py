from typing import Annotated
from uuid import UUID

from mcp.server.fastmcp import Context, FastMCP
from pydantic import Field

from app.schemas.chart import Extraction
from app.services.chart_service import ChartService
from app.tools.session import call


def register(mcp: FastMCP, service: ChartService) -> None:
    # Thay đổi — Công bố cả hình tròn trong mô tả tool để model chọn đúng công cụ.
    # Đầu vào — UUID, câu hỏi, trang hoặc chart_id. Đầu ra — Extraction có nguồn và số liệu.
    @mcp.tool()
    async def extract_chart(
        file_id: UUID,
        question: Annotated[str, Field(min_length=1, max_length=600)],
        ctx: Context,
        page_number: Annotated[int, Field(ge=1)] | None = None,
        chart_id: str | None = None,
    ) -> Extraction:
        """Read a bar or pie chart when asked about values or comparisons in a PDF.
        Use the authorized attachment UUID and 1-based page or a chart_id from
        list_document_charts. If several charts are on the page, pass chart_id.
        Answer from chart.values and context, cite source.url and source.page,
        mark axis and sector estimates as approximate. For pie charts, largest_slice
        identifies a dominant slice when available. Leave unreadable values unknown.
        """
        return await call(ctx, service.extract, file_id, question, page_number, chart_id)
