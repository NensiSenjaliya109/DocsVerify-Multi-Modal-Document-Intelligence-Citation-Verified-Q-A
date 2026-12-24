"""Document upload, management, PDF streaming, and checkpoint retry endpoints."""

import re
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import (
    Document,
    DocumentPage,
    ExtractedFigure,
    ExtractedTable,
    IngestionJob,
    ProcessingCheckpoint,
    ProcessingLog,
)
from app.schemas import (
    CheckpointSchema,
    DocumentDetailResponse,
    DocumentSummary,
    FigureDetail,
    IngestionJobSchema,
    PageDetail,
    ProcessingLogSchema,
    RetryRequest,
    TableDetail,
    UploadResponse,
)
from app.security import verify_api_key
from app.services.ingestion_pipeline import IngestionPipeline
from app.storage import get_storage

router = APIRouter(prefix="/documents", tags=["Documents"], dependencies=[Depends(verify_api_key)])
settings = get_settings()


def _infer_entities(doc: Document, tables: List[ExtractedTable]) -> Dict[str, List[str]]:
    years = sorted({str(doc.fiscal_year)} if doc.fiscal_year else set())
    metrics = []
    for t in tables:
        for row in (t.raw_json or [])[1:12]:
            if row and row[0]:
                lbl = row[0].strip()
                if 2 < len(lbl) <= 60 and lbl not in metrics:
                    metrics.append(lbl)
        for h in (t.headers or []):
            for y in re.findall(r"\b20\d{2}\b", h or ""):
                if y not in years:
                    years.append(y)
    return {
        "companies": [doc.company_name] if doc.company_name else [],
        "fiscal_years": sorted(set(years)),
        "metrics": metrics[:12],
    }


def _to_summary(
    doc: Document,
    db: Session,
    *,
    counts: Optional[Dict[str, int]] = None,
) -> DocumentSummary:
    if counts is None:
        table_count = db.query(ExtractedTable).filter_by(document_id=doc.id).count()
        figure_count = db.query(ExtractedFigure).filter_by(document_id=doc.id).count()
        failed_pages = db.query(DocumentPage).filter_by(document_id=doc.id, status="failed").count()
        failed_checkpoints = (
            db.query(ProcessingCheckpoint)
            .filter_by(document_id=doc.id, status="failed")
            .count()
        )
        warning_pages = (
            db.query(DocumentPage)
            .filter(DocumentPage.document_id == doc.id, DocumentPage.needs_review.is_(True))
            .count()
        )
    else:
        table_count = counts.get("table_count", 0)
        figure_count = counts.get("figure_count", 0)
        failed_pages = counts.get("failed_pages", 0)
        failed_checkpoints = counts.get("failed_checkpoints", 0)
        warning_pages = counts.get("warning_pages", 0)
    return DocumentSummary(
        id=doc.id,
        filename=doc.filename,
        original_filename=doc.original_filename,
        file_size_bytes=doc.file_size_bytes,
        page_count=doc.page_count,
        company_name=doc.company_name,
        document_type=doc.document_type,
        fiscal_year=doc.fiscal_year,
        title=doc.title,
        status=doc.status,
        current_stage=doc.current_stage,
        progress_percent=doc.progress_percent,
        processing_duration_ms=doc.processing_duration_ms,
        total_tokens_used=doc.total_tokens_used or 0,
        embedding_model=doc.embedding_model,
        embedding_dimension=doc.embedding_dimension,
        warnings=doc.warnings or [],
        error_message=doc.error_message,
        table_count=table_count,
        figure_count=figure_count,
        failed_page_count=failed_pages,
        failed_checkpoint_count=failed_checkpoints,
        warning_page_count=warning_pages,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


def _dispatch_ingestion(db: Session, doc: Document, job: IngestionJob, pages=None, stages=None, force: bool = False):
    if settings.celery_task_always_eager:
        pipeline = IngestionPipeline()
        pipeline.run(
            db,
            document_id=doc.id,
            job_id=job.id,
            target_pages=pages,
            target_stages=stages,
            force=force,
        )
    else:
        from app.workers.tasks import ingest_document_task
        task = ingest_document_task.delay(
            document_id=doc.id,
            job_id=job.id,
            target_pages=pages,
            target_stages=stages,
            force=force,
        )
        job.celery_task_id = task.id
        db.commit()


@router.post("/upload", response_model=UploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    company_name: Optional[str] = Form(default=None),
    document_type: Optional[str] = Form(default="annual_report"),
    fiscal_year: Optional[int] = Form(default=None),
    title: Optional[str] = Form(default=None),
    db: Session = Depends(get_db),
):
    storage = get_storage()
    safe_name, rel_path, sha256, size_bytes = await storage.save_upload(file)

    # Idempotent duplicate upload prevention
    existing = db.query(Document).filter_by(file_hash=sha256).first()
    if existing:
        return UploadResponse(
            document_id=existing.id,
            job_id=None,
            filename=existing.original_filename,
            status=existing.status,
            duplicate=True,
            message="Duplicate PDF detected (matching SHA-256 hash). Returning existing document.",
        )

    doc = Document(
        filename=safe_name,
        original_filename=file.filename or safe_name,
        file_path=rel_path,
        file_hash=sha256,
        file_size_bytes=size_bytes,
        company_name=company_name.strip() if company_name else None,
        document_type=document_type,
        fiscal_year=fiscal_year,
        title=title.strip() if title else None,
        status="queued",
        current_stage="queued",
        progress_percent=0.0,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    job = IngestionJob(
        document_id=doc.id,
        status="queued",
        current_stage="queued",
        idempotency_key=f"ingest:{sha256[:24]}",
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    _dispatch_ingestion(db, doc, job)
    db.refresh(doc)
    db.refresh(job)

    return UploadResponse(
        document_id=doc.id,
        job_id=job.id,
        filename=doc.original_filename,
        status=doc.status,
        duplicate=False,
        message="Document uploaded and ingestion started.",
    )


@router.get("", response_model=List[DocumentSummary])
def list_documents(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    company: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    q = db.query(Document)
    if status_filter:
        q = q.filter(Document.status == status_filter)
    if company:
        q = q.filter(Document.company_name.ilike(f"%{company}%"))
    docs = q.order_by(Document.created_at.desc()).all()
    if not docs:
        return []

    # Batch all counts in constant O(1) SQL queries instead of N+1 round-trips per document
    doc_ids = [d.id for d in docs]
    table_counts = dict(
        db.query(ExtractedTable.document_id, func.count(ExtractedTable.id))
        .filter(ExtractedTable.document_id.in_(doc_ids))
        .group_by(ExtractedTable.document_id)
        .all()
    )
    figure_counts = dict(
        db.query(ExtractedFigure.document_id, func.count(ExtractedFigure.id))
        .filter(ExtractedFigure.document_id.in_(doc_ids))
        .group_by(ExtractedFigure.document_id)
        .all()
    )
    failed_page_counts = dict(
        db.query(DocumentPage.document_id, func.count(DocumentPage.id))
        .filter(DocumentPage.document_id.in_(doc_ids), DocumentPage.status == "failed")
        .group_by(DocumentPage.document_id)
        .all()
    )
    warning_page_counts = dict(
        db.query(DocumentPage.document_id, func.count(DocumentPage.id))
        .filter(DocumentPage.document_id.in_(doc_ids), DocumentPage.needs_review.is_(True))
        .group_by(DocumentPage.document_id)
        .all()
    )
    failed_cp_counts = dict(
        db.query(ProcessingCheckpoint.document_id, func.count(ProcessingCheckpoint.id))
        .filter(ProcessingCheckpoint.document_id.in_(doc_ids), ProcessingCheckpoint.status == "failed")
        .group_by(ProcessingCheckpoint.document_id)
        .all()
    )

    return [
        _to_summary(
            d,
            db,
            counts={
                "table_count": table_counts.get(d.id, 0),
                "figure_count": figure_counts.get(d.id, 0),
                "failed_pages": failed_page_counts.get(d.id, 0),
                "warning_pages": warning_page_counts.get(d.id, 0),
                "failed_checkpoints": failed_cp_counts.get(d.id, 0),
            },
        )
        for d in docs
    ]


@router.get("/{document_id}", response_model=DocumentDetailResponse)
def get_document(document_id: str, db: Session = Depends(get_db)):
    doc = db.query(Document).filter_by(id=document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    pages = db.query(DocumentPage).filter_by(document_id=document_id).order_by(DocumentPage.page_number).all()
    tables = db.query(ExtractedTable).filter_by(document_id=document_id).order_by(ExtractedTable.page_number, ExtractedTable.table_index).all()
    figures = db.query(ExtractedFigure).filter_by(document_id=document_id).order_by(ExtractedFigure.page_number, ExtractedFigure.figure_index).all()
    checkpoints = db.query(ProcessingCheckpoint).filter_by(document_id=document_id).order_by(ProcessingCheckpoint.page_number, ProcessingCheckpoint.stage).all()
    latest_job = db.query(IngestionJob).filter_by(document_id=document_id).order_by(IngestionJob.created_at.desc()).first()

    summary = _to_summary(doc, db)
    return DocumentDetailResponse(
        **summary.model_dump(),
        pages=[PageDetail.model_validate(p) for p in pages],
        tables=[TableDetail.model_validate(t) for t in tables],
        figures=[FigureDetail.model_validate(f) for f in figures],
        checkpoints=[CheckpointSchema.model_validate(c) for c in checkpoints],
        latest_job=IngestionJobSchema.model_validate(latest_job) if latest_job else None,
        entities=_infer_entities(doc, tables),
    )


@router.get("/{document_id}/file")
def get_document_pdf(document_id: str, db: Session = Depends(get_db)):
    doc = db.query(Document).filter_by(id=document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    storage = get_storage()
    abs_path = storage.resolve_path(doc.file_path)
    if not abs_path.exists():
        raise HTTPException(status_code=404, detail="PDF file missing from storage.")
    return FileResponse(
        path=str(abs_path),
        media_type="application/pdf",
        filename=doc.original_filename,
        headers={"Accept-Ranges": "bytes"},
    )


@router.post("/{document_id}/retry", response_model=UploadResponse)
def retry_document(
    document_id: str,
    body: RetryRequest = RetryRequest(),
    db: Session = Depends(get_db),
):
    doc = db.query(Document).filter_by(id=document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    # Default to retrying only failed pages if none specified
    target_pages = body.pages
    if not target_pages and not body.force:
        failed_cps = (
            db.query(ProcessingCheckpoint)
            .filter_by(document_id=document_id, status="failed")
            .all()
        )
        failed_nums = sorted({cp.page_number for cp in failed_cps if cp.page_number > 0})
        if failed_nums:
            target_pages = failed_nums

    job = IngestionJob(
        document_id=doc.id,
        status="queued",
        current_stage="retrying",
        retry_count=1,
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    _dispatch_ingestion(db, doc, job, pages=target_pages, stages=body.stages, force=body.force)
    db.refresh(doc)
    return UploadResponse(
        document_id=doc.id,
        job_id=job.id,
        filename=doc.original_filename,
        status=doc.status,
        duplicate=False,
        message=f"Retry completed/dispatched for pages={target_pages or 'all remaining'}.",
    )


@router.get("/{document_id}/logs", response_model=List[ProcessingLogSchema])
def get_document_logs(document_id: str, db: Session = Depends(get_db)):
    logs = (
        db.query(ProcessingLog)
        .filter_by(document_id=document_id)
        .order_by(ProcessingLog.created_at.desc())
        .limit(100)
        .all()
    )
    return [ProcessingLogSchema.model_validate(l) for l in logs]


@router.get("/{document_id}/figures/{figure_id}/image")
def get_figure_image(document_id: str, figure_id: str, db: Session = Depends(get_db)):
    fig = db.query(ExtractedFigure).filter_by(id=figure_id, document_id=document_id).first()
    if not fig or not fig.image_path:
        raise HTTPException(status_code=404, detail="Figure image not found.")
    storage = get_storage()
    abs_path = storage.resolve_path(fig.image_path)
    if not abs_path.exists():
        raise HTTPException(status_code=404, detail="Figure image file missing from storage.")
    ext = abs_path.suffix.lower().lstrip(".")
    media_type = {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "webp": "image/webp",
    }.get(ext, "application/octet-stream")
    return FileResponse(path=str(abs_path), media_type=media_type)


@router.delete("/{document_id}", status_code=status.HTTP_200_OK)
def delete_document(document_id: str, db: Session = Depends(get_db)):
    doc = db.query(Document).filter_by(id=document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    storage = get_storage()
    # Clean up stored PDF, extracted figures, and cached scanned page images
    figs = db.query(ExtractedFigure).filter_by(document_id=document_id).all()
    for f in figs:
        if f.image_path:
            storage.delete_file(f.image_path)
    pages = db.query(DocumentPage).filter_by(document_id=document_id).all()
    for p in pages:
        if p.page_image_path:
            storage.delete_file(p.page_image_path)
    storage.delete_file(doc.file_path)
    db.delete(doc)
    db.commit()
    return {"deleted": True, "document_id": document_id}
