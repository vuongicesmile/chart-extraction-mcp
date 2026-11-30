import re
from dataclasses import dataclass
from urllib.parse import unquote
from uuid import UUID

import httpx

from app.settings import Settings


class ChartError(Exception):
    """A safe error that can be exposed to a caller."""


@dataclass(frozen=True)
class ResolvedPDF:
    file_id: UUID
    filename: str
    content: bytes
    url: str


# Thay đổi — Lọc metadata để loại mục không phải PDF, tránh tải nhầm ảnh hoặc URL.
# Đầu vào — Danh sách đính kèm. Đầu ra — Tập UUID hợp lệ, đã loại trùng.
def attached_pdfs(files: list[dict]) -> set[UUID]:
    ids = set()
    for file in files:
        if not isinstance(file, dict) or file.get("type") != "file":
            continue
        name = file.get("name")
        if not isinstance(name, str) or not name.lower().endswith(".pdf"):
            continue
        try:
            # Chỉ giữ UUID vì endpoint nội dung nhận ID, không nhận tên tệp hoặc đường dẫn.
            ids.add(UUID(str(file.get("id"))))
        except ValueError:
            continue
    return ids


# Thay đổi — Tìm tệp của câu hỏi tiếp nối theo nhánh đang dùng, kể cả khi lượt mới thiếu tệp.
# Đầu vào — JSON chat và ID tin nhắn. Đầu ra — UUID PDF gần nhất hoặc lỗi thiếu lượt chat.
def chat_pdfs(chat: dict, message_id: str) -> set[UUID]:
    messages = (chat.get("history") or {}).get("messages") or {}
    message = messages.get(message_id)
    if message is None:
        raise ChartError(
            "This chat turn is unavailable. Attach a PDF or pass an authorized file_id."
        )
    visited = set()
    # Chặn vòng lặp nếu dữ liệu parentId bất thường; tìm tệp ở các lượt có role=user.
    while message and message.get("id") not in visited:
        visited.add(message.get("id"))
        if message.get("role") == "user":
            ids = attached_pdfs(message.get("files") or [])
            if ids:
                # Ưu tiên lượt gần nhất có PDF để tệp mới thay tệp cũ trong câu hỏi tiếp theo.
                return ids
        # Theo nhánh của lượt hiện tại để câu hỏi tiếp nối không lấy nhầm tệp ở nhánh khác.
        message = messages.get(message.get("parentId"))
    # Một số chat lưu file ở cấp chat, nên dùng danh sách đó khi nhánh không có PDF.
    return attached_pdfs(chat.get("files") or [])


class FileResolver:
    def __init__(self, settings: Settings, http: httpx.AsyncClient):
        self.settings = settings
        self.http = http

    async def authenticate(self, authorization: str) -> bool:
        response = await self.http.get(
            f"{str(self.settings.openwebui_url).rstrip('/')}/api/v1/auths/",
            headers={"Authorization": authorization},
        )
        if response.status_code in (401, 403, 404):
            return False
        response.raise_for_status()
        return response.status_code == 200

    # Thay đổi — Tự tìm file_id bằng phiên người dùng vì model thường chỉ biết chart_number.
    # Đầu vào — ID chat, tin nhắn và bearer. Đầu ra — Một UUID hoặc lỗi xác định tệp.
    async def attachment(self, chat_id: str, message_id: str, authorization: str) -> UUID:
        # Kiểm tra UUID trước khi dùng chat_id trong URL và message_id để tra metadata.
        try:
            chat_uuid = UUID(chat_id)
            message_uuid = UUID(message_id)
        except ValueError as error:
            raise ChartError(
                "Attach a PDF in a saved Open WebUI chat with chart headers configured, "
                "or pass an authorized file_id."
            ) from error
        upstream = str(self.settings.openwebui_url).rstrip("/")
        # Dùng cùng phiên Open WebUI để quyền đọc chat được kiểm tra ở nơi lưu dữ liệu.
        try:
            response = await self.http.get(
                f"{upstream}/api/v1/chats/{chat_uuid}", headers={"Authorization": authorization}
            )
        except httpx.HTTPError as error:
            raise ChartError("Open WebUI chat service is unavailable.") from error
        if response.status_code != 200:
            raise ChartError("Chat unavailable for this Open WebUI session.")
        # Chat trả về 0, 1 hoặc nhiều PDF. Chỉ một ứng viên mới đủ để đọc tự động.
        ids = chat_pdfs(response.json()["chat"], str(message_uuid))
        if not ids:
            raise ChartError("Attach a PDF to this chat or pass an authorized file_id.")
        if len(ids) > 1:
            # Buộc chỉ rõ tệp khi có nhiều ứng viên, tránh trả số liệu từ sai tài liệu.
            raise ChartError(
                "Multiple PDFs are attached. Ask the user to send the intended PDF by itself "
                "or pass its authorized file_id."
            )
        # Trả UUID để resolve() kiểm tra quyền tải lại nội dung trước khi tra cache.
        return ids.pop()

    async def resolve(self, file_id: UUID, authorization: str) -> ResolvedPDF:
        path = f"/api/v1/files/{file_id}/content"
        endpoint = str(self.settings.openwebui_url).rstrip("/") + path
        public = self.settings.openwebui_public_url
        try:
            async with self.http.stream(
                "GET", endpoint, headers={"Authorization": authorization}
            ) as response:
                if response.status_code in (401, 403, 404):
                    raise ChartError("PDF unavailable for this Open WebUI session.")
                if response.status_code != 200:
                    raise ChartError("Open WebUI could not return the original PDF.")
                announced = response.headers.get("content-length", "")
                if announced.isdecimal() and int(announced) > self.settings.max_pdf_bytes:
                    raise ChartError("PDF exceeds the configured size limit.")
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(content) + len(chunk) > self.settings.max_pdf_bytes:
                        raise ChartError("PDF exceeds the configured size limit.")
                    content.extend(chunk)
                disposition = response.headers.get("content-disposition", "")
        except httpx.HTTPError as error:
            raise ChartError("Open WebUI file service is unavailable.") from error
        if b"%PDF-" not in content[:1024]:
            raise ChartError("The selected file is not a PDF.")
        match = re.search(r"filename\*=(?:UTF-8'')([^;]+)", disposition, re.IGNORECASE)
        raw_name = unquote(match[1].strip().strip('"')) if match else ""
        filename = raw_name.replace("\\", "/").rsplit("/", 1)[-1].strip() or f"{file_id}.pdf"
        return ResolvedPDF(
            file_id=file_id,
            filename=filename,
            content=bytes(content),
            url=(str(public).rstrip("/") if public else "") + path,
        )
