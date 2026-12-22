"""Monitoring, API usage tracking, latency, and health metrics endpoints."""

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    ApiUsageMetric,
    Document,
    DocumentChunk,
    DocumentPage,
    ExtractedFigure,
    ExtractedTable,
    ProcessingCheckpoint,
    ProcessingLog,
    QueryRecord,
)
from app.schemas import MonitoringOverviewResponse, ProcessingLogSchema
from app.security import verify_api_key
from app.services.rate_limiter import api_rate_limiter

router = APIRouter(prefix="/monitoring", tags=["Monitoring"], dependencies=[Depends(verify_api_key)])


@router.get("/overview", response_model=MonitoringOverviewResponse)
def get_monitoring_overview(db: Session = Depends(get_db)):
    docs = db.query(Document).order_by(Document.created_at.desc()).all()
    total_documents = len(docs)
    completed_documents = sum(1 for d in docs if d.status in ("completed", "completed_with_warnings"))
    failed_documents = sum(1 for d in docs if d.status == "failed")
    processing_documents = sum(1 for d in docs if d.status in ("queued", "processing"))

    total_pages_processed = db.query(DocumentPage).filter(DocumentPage.status.in_(["completed", "warning"])).count()
    total_tables_extracted = db.query(ExtractedTable).count()
    total_figures_extracted = db.query(ExtractedFigure).count()
    total_chunks = db.query(DocumentChunk).count()
    total_queries = db.query(QueryRecord).count()

    avg_proc = db.query(func.avg(Document.processing_duration_ms)).filter(Document.processing_duration_ms.isnot(None)).scalar() or 0.0
    avg_q_lat = db.query(func.avg(QueryRecord.latency_ms)).scalar() or 0.0

    total_api_calls = db.query(ApiUsageMetric).count()
    total_tokens_used = int(db.query(func.sum(ApiUsageMetric.total_tokens)).scalar() or 0)
    total_api_failures = db.query(ApiUsageMetric).filter(ApiUsageMetric.success.is_(False)).count()
    failure_rate_percent = round((total_api_failures / total_api_calls) * 100.0, 2) if total_api_calls > 0 else 0.0
    total_retries = int(db.query(func.sum(ProcessingCheckpoint.retry_count)).scalar() or 0)
    failed_checkpoints_count = db.query(ProcessingCheckpoint).filter_by(status="failed").count()

    extraction_warnings_count = sum(len(d.warnings or []) for d in docs)
    snap = api_rate_limiter.snapshot()

    recent_logs = db.query(ProcessingLog).order_by(ProcessingLog.created_at.desc()).limit(30).all()
    recent_queries = db.query(QueryRecord).order_by(QueryRecord.created_at.desc()).limit(15).all()

    return MonitoringOverviewResponse(
        total_documents=total_documents,
        completed_documents=completed_documents,
        failed_documents=failed_documents,
        processing_documents=processing_documents,
        total_pages_processed=total_pages_processed,
        total_tables_extracted=total_tables_extracted,
        total_figures_extracted=total_figures_extracted,
        total_chunks=total_chunks,
        total_queries=total_queries,
        avg_processing_duration_ms=round(float(avg_proc), 1),
        avg_query_latency_ms=round(float(avg_q_lat), 1),
        total_api_calls=total_api_calls,
        total_tokens_used=total_tokens_used,
        total_api_failures=total_api_failures,
        failure_rate_percent=failure_rate_percent,
        total_retries=total_retries,
        current_rpm=snap.current_rpm,
        current_tpm=snap.current_tpm,
        rpm_limit=snap.rpm_limit,
        tpm_limit=snap.tpm_limit,
        extraction_warnings_count=extraction_warnings_count,
        failed_checkpoints_count=failed_checkpoints_count,
        documents_status=[
            {
                "id": d.id,
                "filename": d.original_filename,
                "company_name": d.company_name,
                "status": d.status,
                "current_stage": d.current_stage,
                "progress_percent": d.progress_percent,
                "page_count": d.page_count,
                "duration_ms": d.processing_duration_ms,
                "tokens_used": d.total_tokens_used or 0,
                "warnings_count": len(d.warnings or []),
            }
            for d in docs
        ],
        recent_logs=[ProcessingLogSchema.model_validate(l) for l in recent_logs],
        recent_queries=[
            {
                "id": q.id,
                "question": q.question,
                "question_type": q.question_type,
                "retrieval_strategy": q.retrieval_strategy,
                "latency_ms": q.latency_ms,
                "total_tokens": q.total_tokens,
                "insufficient_evidence": q.insufficient_evidence,
                "verification_passed": q.verification_passed,
                "created_at": q.created_at.isoformat(),
            }
            for q in recent_queries
        ],
    )
