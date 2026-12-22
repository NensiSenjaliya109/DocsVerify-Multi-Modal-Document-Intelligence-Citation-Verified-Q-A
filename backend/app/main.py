"""FastAPI application entrypoint."""

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import documents, jobs, monitoring, qa
from app.config import get_settings
from app.database import init_db
from app.logging_config import configure_logging
from app.security import enforce_http_rate_limit

settings = get_settings()
configure_logging(debug=settings.debug)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.storage_path  # Ensure storage dirs exist
    init_db()
    yield


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description=(
        "Production-minded Multi-Modal Document ETL & Citation-Verified Q&A System "
        "featuring PyMuPDF/pdfplumber/OCR extraction, checkpoint-resumable Celery workers, "
        "hybrid vector+SQL retrieval, and claim-level citation verification."
    ),
    lifespan=lifespan,
    dependencies=[Depends(enforce_http_rate_limit)],
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

API_PREFIX = "/api/v1"
app.include_router(documents.router, prefix=API_PREFIX)
app.include_router(qa.router, prefix=API_PREFIX)
app.include_router(jobs.router, prefix=API_PREFIX)
app.include_router(monitoring.router, prefix=API_PREFIX)


@app.get("/health", tags=["Health"])
def health_check():
    return {
        "status": "ok",
        "app": settings.app_name,
        "database_dialect": "postgresql" if settings.is_postgres else "sqlite",
        "llm_provider": settings.llm_provider,
        "embedding_provider": settings.embedding_provider,
        "embedding_dimension": settings.embedding_dimension,
        "ocr_provider": settings.ocr_provider,
    }
