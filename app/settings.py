from pathlib import Path
from typing import Literal

from pydantic import AnyHttpUrl, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_ignore_empty=True)
    openwebui_url: AnyHttpUrl = AnyHttpUrl("http://open-webui:8080")
    openwebui_public_url: AnyHttpUrl | None = None
    cache_path: Path = Path("data/charts.sqlite3")
    max_pdf_bytes: int = Field(25_000_000, ge=1024, le=100_000_000)
    max_pages_per_scan: int = Field(10, ge=1, le=30)
    cache_ttl_hours: int = Field(168, ge=1, le=720)
    # Cần tắt cache khi debug để xem bước trích xuất. Env false → giữ tất cả lượt đọc độc lập.
    chart_cache_enabled: bool = True
    allowed_hosts: str = "localhost,127.0.0.1,chart-mcp"
    vision_base_url: AnyHttpUrl | None = None
    vision_api_key: SecretStr | None = None
    vision_model: str = ""
    vision_max_tokens: int = Field(1000, ge=100, le=8192)
    ocr_language: str = Field("eng", pattern=r"^[a-zA-Z_]+(?:\+[a-zA-Z_]+)*$")
    # Giới hạn mức log hợp lệ để startup báo lỗi sớm khi nhập sai. DEBUG mở log hình học/OCR.
    chart_log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # Mặc định tắt vì caption và giá trị có thể là dữ liệu nhạy cảm. true → cho phép ghi nội dung.
    chart_log_values: bool = False

    # Bật riêng cho ingest. Khóa nội bộ cho backend đã kiểm quyền gửi byte PDF.
    chart_enrichment_enabled: bool = False
    chart_ingestion_key: SecretStr | None = None
    chart_vision_fallback_enabled: bool = False
    # Giới hạn theo tài liệu và theo process để nhiều upload không làm cạn RAM/OCR.
    chart_max_pages: int = Field(100, ge=1, le=2000)
    chart_max_charts: int = Field(100, ge=1, le=2000)
    chart_concurrency: int = Field(2, ge=1, le=8)
