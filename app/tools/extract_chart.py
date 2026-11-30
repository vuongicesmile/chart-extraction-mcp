from typing import Annotated
from uuid import UUID

from mcp.server.fastmcp import Context, FastMCP
from pydantic import Field

from app.schemas.chart import Extraction
from app.services.chart_service import ChartService
from app.tools.session import call


def register(mcp: FastMCP, service: ChartService) -> None:
    # Thay đổi — Cho model chỉ gửi số hình khi chat đã có PDF, giảm nguy cơ tự đoán UUID.
    # Đầu vào — Ví dụ {"chart_number": 6}. Đầu ra — Extraction có số liệu và nguồn PDF.
    @mcp.tool()
    async def extract_chart(
        ctx: Context,
        # UUID là tùy chọn vì service có thể tự tìm từ ID chat và tin nhắn.
        file_id: UUID | None = None,
        page_number: Annotated[int, Field(ge=1)] | None = None,
        chart_id: str | None = None,
        # Số hình là số trong chú thích. question bổ sung ngữ cảnh và có thể để trống.
        chart_number: Annotated[int, Field(ge=1)] | None = None,
        question: Annotated[str, Field(max_length=600)] = "",
    ) -> Extraction:
        """Read a bar or pie chart in an attached PDF and return every readable data point.
        Call directly for questions like "What data is in Chart 1?" or "Biểu đồ 1 có
        những số liệu gì?". Call this tool first with chart_number=1. Omit file_id for
        the chat's PDF unless an authorized attachment UUID is already known. Never
        invent a UUID. chart_number uses the printed caption number when found,
        otherwise it counts detected charts in document order starting at 1.
        If the user specifies a PDF page, pass page_number. Use chart_id for a chart
        already identified by list_document_charts. For general data questions, copy
        each row in display_values verbatim to preserve the label, value and unit.
        Keep chart.values series distinct even when labels repeat. For return counts,
        compare counts only; computing rates also requires the totals for each category.
        Cite source.url and source.page, and leave unknown values unknown.
        """
        # Open WebUI chuyển ID trong header để tool biết nên nối với lượt chat nào.
        # Đầu vào — Request MCP. Đầu ra — Header metadata hoặc dict rỗng.
        request = ctx.request_context.request
        headers = request.headers if request is not None else {}
        # call chuyển phiên và metadata để service tìm PDF rồi kiểm tra quyền đọc.
        return await call(
            ctx,
            service.extract,
            file_id,
            question,
            page_number,
            chart_id,
            chart_number=chart_number,
            chat_id=headers.get("X-Chart-Chat-Id", ""),
            message_id=headers.get("X-Chart-Message-Id", ""),
        )
