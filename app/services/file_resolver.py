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


def attached_pdfs(files: list[dict]) -> set[UUID]:
    ids = set()
    for file in files:
        if not isinstance(file, dict) or file.get("type") != "file":
            continue
        name = file.get("name")
        if not isinstance(name, str) or not name.lower().endswith(".pdf"):
            continue
        try:
            ids.add(UUID(str(file.get("id"))))
        except ValueError:
            continue
    return ids


def chat_pdfs(chat: dict, message_id: str) -> set[UUID]:
    messages = (chat.get("history") or {}).get("messages") or {}
    message = messages.get(message_id)
    if message is None:
        raise ChartError(
            "This chat turn is unavailable. Attach a PDF or pass an authorized file_id."
        )
    visited = set()
    while message and message.get("id") not in visited:
        visited.add(message.get("id"))
        if message.get("role") == "user":
            ids = attached_pdfs(message.get("files") or [])
            if ids:
                return ids
        # Theo nhánh của lượt hiện tại để câu hỏi tiếp nối không lấy nhầm tệp ở nhánh khác.
        message = messages.get(message.get("parentId"))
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

    async def attachment(self, chat_id: str, message_id: str, authorization: str) -> UUID:
        try:
            chat_uuid = UUID(chat_id)
            message_uuid = UUID(message_id)
        except ValueError as error:
            raise ChartError(
                "Attach a PDF in a saved Open WebUI chat with chart headers configured, "
                "or pass an authorized file_id."
            ) from error
        upstream = str(self.settings.openwebui_url).rstrip("/")
        try:
            response = await self.http.get(
                f"{upstream}/api/v1/chats/{chat_uuid}", headers={"Authorization": authorization}
            )
        except httpx.HTTPError as error:
            raise ChartError("Open WebUI chat service is unavailable.") from error
        if response.status_code != 200:
            raise ChartError("Chat unavailable for this Open WebUI session.")
        ids = chat_pdfs(response.json()["chat"], str(message_uuid))
        if not ids:
            raise ChartError("Attach a PDF to this chat or pass an authorized file_id.")
        if len(ids) > 1:
            # Buộc chỉ rõ tệp khi có nhiều ứng viên, tránh trả số liệu từ sai tài liệu.
            raise ChartError(
                "Multiple PDFs are attached. Ask the user to send the intended PDF by itself "
                "or pass its authorized file_id."
            )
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
