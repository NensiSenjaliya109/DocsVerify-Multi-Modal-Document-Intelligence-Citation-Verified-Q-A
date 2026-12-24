"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_SQLITE_URL = f"sqlite:///{(PROJECT_ROOT / 'docuverify_local.db').as_posix()}"
_DEFAULT_STORAGE_DIR = str(PROJECT_ROOT / "storage")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_name: str = "DocuVerify Multi-Modal ETL & Q&A"
    app_env: str = "development"
    debug: bool = True
    secret_key: str = "dev-secret-key-change-in-production"
    allowed_origins: str = "http://localhost:5173,http://localhost:3000,http://127.0.0.1:5173"

    # Database
    database_url: str = _DEFAULT_SQLITE_URL

    # Redis & Celery
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"
    celery_task_always_eager: bool = True
    celery_worker_concurrency: int = 2

    # File Storage (local | supabase)
    storage_backend: str = "local"
    storage_dir: str = _DEFAULT_STORAGE_DIR
    max_upload_size_mb: int = 50
    allowed_upload_extensions: str = ".pdf"
    supabase_url: str = ""
    supabase_service_key: str = ""
    supabase_storage_bucket: str = "documents"

    # OCR Configuration
    ocr_provider: str = "paddleocr"  # gemini | paddleocr | tesseract | none
    ocr_render_dpi: int = 200
    tesseract_cmd: str = "tesseract"
    ocr_min_char_threshold: int = 40

    # Table Extraction
    table_extractor_primary: str = "pdfplumber"
    table_extractor_enable_camelot: bool = False
    multi_page_table_confidence_threshold: float = 0.72

    # AI Provider (configurable)
    llm_provider: str = "mock"  # gemini | mock
    embedding_provider: str = "mock"  # gemini | mock
    gemini_api_key: str = ""
    gemini_llm_model: str = "gemini-3.6-flash"
    gemini_embedding_model: str = "gemini-embedding-2"
    embedding_dimension: int = 768

    # Rate Limiting & Free-Tier Protection
    api_max_rpm: int = 15
    api_max_tpm: int = 100000
    llm_max_retries: int = 3
    llm_retry_base_delay_seconds: float = 1.0
    llm_request_timeout_seconds: int = 45
    max_context_chunks: int = 8
    max_context_chars: int = 18000

    # Security & Access Control
    api_keys: str = ""
    rate_limit_per_minute_http: int = 120

    @property
    def cors_origins(self) -> List[str]:
        return [o.strip().rstrip("/") for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def allowed_extensions_list(self) -> List[str]:
        return [e.strip().lower() for e in self.allowed_upload_extensions.split(",") if e.strip()]

    @property
    def configured_api_keys(self) -> List[str]:
        return [k.strip() for k in self.api_keys.split(",") if k.strip()]

    @property
    def storage_path(self) -> Path:
        p = Path(self.storage_dir).resolve()
        p.mkdir(parents=True, exist_ok=True)
        for sub in ("uploads", "figures", "pages"):
            (p / sub).mkdir(parents=True, exist_ok=True)
        return p

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgresql")

    @field_validator("database_url")
    @classmethod
    def normalize_database_url(cls, v: str) -> str:
        # Render / Railway / Heroku supply postgres:// or postgresql:// URLs;
        # SQLAlchemy 2.0 + psycopg2 requires postgresql+psycopg2://
        if v.startswith("postgres://"):
            return "postgresql+psycopg2://" + v[len("postgres://") :]
        if v.startswith("postgresql://"):
            return "postgresql+psycopg2://" + v[len("postgresql://") :]
        return v

    @field_validator("embedding_dimension")
    @classmethod
    def validate_embedding_dim(cls, v: int) -> int:
        if v <= 0 or v > 4096:
            raise ValueError("embedding_dimension must be between 1 and 4096")
        return v


@lru_cache()
def get_settings() -> Settings:
    return Settings()
