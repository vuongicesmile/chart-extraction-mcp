from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError

from app.services.file_resolver import ChartError


# Thay đổi — Nhận đối số theo tên để chuyển chat_id, message_id và chart_number xuống service.
# Đầu vào — Context MCP, hàm đích và đối số. Đầu ra — Kết quả hoặc ToolError.
async def call(ctx: Context, operation, *arguments, **options):
    request = ctx.request_context.request
    authorization = request.headers.get("authorization", "") if request is not None else ""
    try:
        # Truyền cùng bearer để quyền tệp được kiểm tra theo người đang chat.
        return await operation(*arguments, authorization=authorization, **options)
    except ChartError as error:
        raise ToolError(str(error)) from error
