"""Celery background tasks with exponential backoff retries and checkpoint recovery."""

from typing import List, Optional

from app.celery_app import celery_app
from app.database import SessionLocal
from app.logging_config import get_logger
from app.services.ingestion_pipeline import IngestionPipeline

logger = get_logger(__name__)


def _execute_ingestion(
    document_id: str,
    job_id: Optional[str] = None,
    target_pages: Optional[List[int]] = None,
    target_stages: Optional[List[str]] = None,
    force: bool = False,
):
    """Shared ingestion runner safe to call from any Celery task without recursive task binding."""
    db = SessionLocal()
    try:
        pipeline = IngestionPipeline()
        job = pipeline.run(
            db,
            document_id=document_id,
            job_id=job_id,
            target_pages=target_pages,
            target_stages=target_stages,
            force=force,
        )
        return {
            "job_id": job.id,
            "document_id": document_id,
            "status": job.status,
            "processed_pages": job.processed_pages,
            "failed_pages": job.failed_pages,
        }
    except Exception as exc:
        logger.exception("ingest_document_task_failed", document_id=document_id, error=str(exc))
        raise
    finally:
        db.close()


@celery_app.task(
    bind=True,
    name="app.workers.tasks.ingest_document_task",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_backoff_max=120,
    retry_jitter=True,
    max_retries=3,
)
def ingest_document_task(
    self,
    document_id: str,
    job_id: Optional[str] = None,
    target_pages: Optional[List[int]] = None,
    target_stages: Optional[List[str]] = None,
    force: bool = False,
):
    """Run full or resumed checkpoint-based document ingestion."""
    return _execute_ingestion(
        document_id=document_id,
        job_id=job_id,
        target_pages=target_pages,
        target_stages=target_stages,
        force=force,
    )


@celery_app.task(
    bind=True,
    name="app.workers.tasks.retry_document_pages_task",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=2,
)
def retry_document_pages_task(
    self,
    document_id: str,
    job_id: Optional[str] = None,
    pages: Optional[List[int]] = None,
    stages: Optional[List[str]] = None,
    force: bool = False,
):
    """Retry only specific failed pages or stages without re-running completed work."""
    return _execute_ingestion(
        document_id=document_id,
        job_id=job_id,
        target_pages=pages,
        target_stages=stages,
        force=force,
    )


@celery_app.task(
    name="app.workers.tasks.ocr_page_task",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=3,
)
def ocr_page_task(document_id: str, page_number: int, job_id: Optional[str] = None):
    return _execute_ingestion(
        document_id=document_id,
        job_id=job_id,
        target_pages=[page_number],
        target_stages=["text_extraction", "normalization", "embedding"],
        force=True,
    )


@celery_app.task(
    name="app.workers.tasks.extract_tables_page_task",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=3,
)
def extract_tables_page_task(document_id: str, page_number: int, job_id: Optional[str] = None):
    return _execute_ingestion(
        document_id=document_id,
        job_id=job_id,
        target_pages=[page_number],
        target_stages=["table_extraction", "normalization", "embedding"],
        force=True,
    )


@celery_app.task(
    name="app.workers.tasks.embed_page_task",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=3,
)
def embed_page_task(document_id: str, page_number: int, job_id: Optional[str] = None):
    return _execute_ingestion(
        document_id=document_id,
        job_id=job_id,
        target_pages=[page_number],
        target_stages=["embedding"],
        force=True,
    )
