"""Celery application with Redis broker and dedicated queues for extraction, OCR, tables, and embeddings."""

from celery import Celery

from app.config import get_settings

settings = get_settings()

celery_app = Celery(
    "docuverify_workers",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_always_eager=settings.celery_task_always_eager,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    worker_concurrency=settings.celery_worker_concurrency,
    task_routes={
        "app.workers.tasks.ingest_document_task": {"queue": "ingestion"},
        "app.workers.tasks.retry_document_pages_task": {"queue": "ingestion"},
        "app.workers.tasks.ocr_page_task": {"queue": "ocr"},
        "app.workers.tasks.extract_tables_page_task": {"queue": "tables"},
        "app.workers.tasks.embed_page_task": {"queue": "embeddings"},
    },
    task_default_queue="default",
)
