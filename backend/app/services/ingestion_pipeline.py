"""Checkpoint-resumable, idempotent multi-modal document ingestion pipeline.

Stages per page:
  1. text_extraction (PyMuPDF + OCR fallback for scanned pages)
  2. table_extraction (pdfplumber with cell bboxes and structured rows/cells)
  3. figure_extraction (embedded images/charts with captions)
  4. normalization (chunking with preserved bounding boxes)
  5. embedding (vector embeddings with model/dimension compatibility check)

Document-level stage:
  - multi_page_table_merge (links consecutive-page tables or flags uncertain joins)
"""

import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set

from sqlalchemy.orm import Session

from app.config import get_settings
from app.logging_config import get_logger
from app.models import (
    Document,
    DocumentChunk,
    DocumentPage,
    ExtractedFigure,
    ExtractedTable,
    IngestionJob,
    ProcessingCheckpoint,
    ProcessingLog,
    TableCell,
    TableRow,
)
from app.services.ai_provider import (
    EmbeddingProviderMismatchError,
    get_embedding_provider,
    record_api_usage,
)
from app.services.figure_extractor import FigureExtractor
from app.services.normalizer import (
    chunk_page_blocks,
    estimate_token_count,
    format_table_as_text,
)
from app.services.pdf_extractor import PDFTextExtractor
from app.services.table_extractor import (
    TableExtractor,
    evaluate_table_continuation,
    extract_year_from_text,
    parse_numeric_value,
)
from app.storage import LocalFileStorage, get_storage

logger = get_logger(__name__)

PAGE_STAGES = ["text_extraction", "table_extraction", "figure_extraction", "normalization", "embedding"]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _log(
    db: Session,
    document_id: str,
    message: str,
    *,
    job_id: Optional[str] = None,
    page_number: Optional[int] = None,
    stage: Optional[str] = None,
    level: str = "INFO",
    details: Optional[Dict[str, Any]] = None,
) -> None:
    db.add(ProcessingLog(
        document_id=document_id,
        job_id=job_id,
        page_number=page_number,
        stage=stage,
        level=level,
        message=message,
        details_json=details or {},
    ))
    db.commit()


def _get_or_create_checkpoint(
    db: Session,
    document_id: str,
    job_id: Optional[str],
    page_number: int,
    stage: str,
) -> ProcessingCheckpoint:
    cp = (
        db.query(ProcessingCheckpoint)
        .filter_by(document_id=document_id, page_number=page_number, stage=stage)
        .first()
    )
    if cp is None:
        cp = ProcessingCheckpoint(
            document_id=document_id,
            job_id=job_id,
            page_number=page_number,
            stage=stage,
            status="pending",
            retry_count=0,
            max_retries=get_settings().llm_max_retries,
        )
        db.add(cp)
        db.commit()
        db.refresh(cp)
    elif job_id and cp.job_id != job_id:
        cp.job_id = job_id
        db.commit()
    return cp


class IngestionPipeline:
    def __init__(self, storage: Optional[LocalFileStorage] = None):
        self.settings = get_settings()
        self.storage = storage or get_storage()
        self.text_extractor = PDFTextExtractor()
        self.table_extractor = TableExtractor()
        self.figure_extractor = FigureExtractor(storage=self.storage)

    def run(
        self,
        db: Session,
        document_id: str,
        job_id: Optional[str] = None,
        target_pages: Optional[List[int]] = None,
        target_stages: Optional[List[str]] = None,
        force: bool = False,
        fail_on_page: Optional[int] = None,  # Hook used by checkpoint recovery tests
    ) -> IngestionJob:
        start_time = time.monotonic()
        doc = db.query(Document).filter_by(id=document_id).first()
        if not doc:
            raise ValueError(f"Document {document_id} not found.")

        job = db.query(IngestionJob).filter_by(id=job_id).first() if job_id else None
        if not job:
            job = IngestionJob(
                document_id=document_id,
                status="running",
                current_stage="initializing",
                started_at=_utcnow(),
            )
            db.add(job)
            db.commit()
            db.refresh(job)
        else:
            job.status = "running"
            job.started_at = job.started_at or _utcnow()
            db.commit()

        doc.status = "processing"
        doc.current_stage = "initializing"
        doc.error_message = None
        db.commit()

        pdf_abs_path = str(self.storage.resolve_path(doc.file_path))

        # Validate PDF integrity and determine page count
        try:
            page_count = self.text_extractor.get_page_count(pdf_abs_path)
            if page_count <= 0:
                raise ValueError("PDF contains 0 pages.")
        except Exception as exc:
            err = f"Corrupted or unreadable PDF: {exc}"
            doc.status = "failed"
            doc.current_stage = "validation_failed"
            doc.error_message = err
            doc.warnings = list(set((doc.warnings or []) + [err]))
            job.status = "failed"
            job.error_message = err
            job.completed_at = _utcnow()
            job.duration_ms = int((time.monotonic() - start_time) * 1000)
            db.commit()
            _log(db, document_id, err, job_id=job.id, stage="validation", level="ERROR")
            return job

        doc.page_count = page_count
        job.total_pages = page_count
        db.commit()

        pages_to_run = sorted(set(target_pages)) if target_pages else list(range(1, page_count + 1))
        pages_to_run = [p for p in pages_to_run if 1 <= p <= page_count]
        stages_to_run: Set[str] = set(target_stages) if target_stages else set(PAGE_STAGES)

        warnings_collected: List[str] = [] if not target_pages else [
            w for w in (doc.warnings or [])
            if not any(f"page {p}" in w.lower() or f"p.{p}" in w.lower() for p in pages_to_run)
        ]
        failed_page_nums: Set[int] = set()
        total_tokens = doc.total_tokens_used or 0

        # Ensure checkpoints exist for target pages/stages
        for p_num in pages_to_run:
            for st in PAGE_STAGES:
                _get_or_create_checkpoint(db, document_id, job.id, p_num, st)

        for idx, p_num in enumerate(pages_to_run):
            page_failed = False
            try:
                # Simulated failure hook for testing checkpoint resumption
                if fail_on_page is not None and p_num == fail_on_page:
                    raise RuntimeError(f"Simulated worker failure on page {p_num}.")

                # --- Stage 1: Text & OCR extraction ---
                if "text_extraction" in stages_to_run:
                    doc.current_stage = f"text_extraction (p.{p_num}/{page_count})"
                    job.current_stage = doc.current_stage
                    db.commit()
                    page_warnings = self._stage_text_extraction(db, doc, job, pdf_abs_path, p_num, force=force)
                    warnings_collected.extend(page_warnings)

                # --- Stage 2: Table extraction ---
                if "table_extraction" in stages_to_run:
                    doc.current_stage = f"table_extraction (p.{p_num}/{page_count})"
                    job.current_stage = doc.current_stage
                    db.commit()
                    tbl_warnings = self._stage_table_extraction(db, doc, job, pdf_abs_path, p_num, force=force)
                    warnings_collected.extend(tbl_warnings)

                # --- Stage 3: Figure extraction ---
                if "figure_extraction" in stages_to_run:
                    doc.current_stage = f"figure_extraction (p.{p_num}/{page_count})"
                    job.current_stage = doc.current_stage
                    db.commit()
                    self._stage_figure_extraction(db, doc, job, pdf_abs_path, p_num, force=force)

                # --- Stage 4: Normalization & chunking ---
                if "normalization" in stages_to_run:
                    doc.current_stage = f"normalization (p.{p_num}/{page_count})"
                    job.current_stage = doc.current_stage
                    db.commit()
                    self._stage_normalization(db, doc, job, p_num, force=force)

                # --- Stage 5: Embeddings ---
                if "embedding" in stages_to_run:
                    doc.current_stage = f"embedding (p.{p_num}/{page_count})"
                    job.current_stage = doc.current_stage
                    db.commit()
                    tok = self._stage_embedding(db, doc, job, p_num, force=force)
                    total_tokens += tok

            except Exception as exc:
                page_failed = True
                failed_page_nums.add(p_num)
                err_msg = str(exc)
                _log(db, document_id, f"Page {p_num} failed: {err_msg}", job_id=job.id, page_number=p_num, level="ERROR")
                # Mark page status as failed while preserving other pages
                pg = db.query(DocumentPage).filter_by(document_id=document_id, page_number=p_num).first()
                if pg is None:
                    pg = DocumentPage(document_id=document_id, page_number=p_num)
                    db.add(pg)
                pg.status = "failed"
                pg.needs_review = True
                pg.error_message = err_msg
                pg.warnings = list(set((pg.warnings or []) + [err_msg]))
                # Ensure the failing checkpoint is recorded
                cp = _get_or_create_checkpoint(db, document_id, job.id, p_num, "text_extraction")
                if cp.status != "completed":
                    cp.status = "failed"
                    cp.retry_count = (cp.retry_count or 0) + 1
                    cp.error_message = err_msg
                db.commit()

            # Update progress
            completed_pages = (
                db.query(DocumentPage)
                .filter(DocumentPage.document_id == document_id, DocumentPage.status.in_(["completed", "warning"]))
                .count()
            )
            doc.progress_percent = round(min(95.0, (completed_pages / max(1, page_count)) * 95.0), 1)
            job.processed_pages = completed_pages
            job.failed_pages = len(failed_page_nums)
            db.commit()

        # --- Document-level stage: multi-page table continuation merge ---
        try:
            doc.current_stage = "multi_page_table_merge"
            job.current_stage = "multi_page_table_merge"
            db.commit()
            merge_warnings = self._stage_multi_page_table_merge(db, doc, job)
            warnings_collected.extend(merge_warnings)
        except Exception as exc:
            msg = f"Multi-page table continuation check failed: {exc}"
            warnings_collected.append(msg)
            _log(db, document_id, msg, job_id=job.id, stage="multi_page_table_merge", level="WARNING")

        # Finalize document & job status
        duration_ms = int((time.monotonic() - start_time) * 1000)
        all_pages = db.query(DocumentPage).filter_by(document_id=document_id).all()
        failed_total = sum(1 for p in all_pages if p.status == "failed")
        warning_total = sum(1 for p in all_pages if p.needs_review or (p.warnings and len(p.warnings) > 0))
        failed_cp_total = (
            db.query(ProcessingCheckpoint)
            .filter_by(document_id=document_id, status="failed")
            .count()
        )
        # Merge remaining page-level and table-level warnings so fixed pages don't leave stale warnings
        db_page_warnings = [w for p in all_pages for w in (p.warnings or [])]
        db_table_warnings = [
            w
            for t in db.query(ExtractedTable).filter_by(document_id=document_id).all()
            for w in (t.warnings or [])
        ]
        unique_warnings = list(dict.fromkeys(warnings_collected + db_page_warnings + db_table_warnings))[:50]

        doc.total_tokens_used = total_tokens
        doc.processing_duration_ms = (doc.processing_duration_ms or 0) + duration_ms
        doc.warnings = unique_warnings
        job.duration_ms = duration_ms
        job.completed_at = _utcnow()
        job.failed_pages = failed_total
        job.processed_pages = sum(1 for p in all_pages if p.status in ("completed", "warning"))

        if failed_total > 0 and job.processed_pages == 0:
            doc.status = "failed"
            job.status = "failed"
            doc.current_stage = "failed"
            doc.error_message = f"{failed_total} page(s) failed during ingestion."
            job.error_message = doc.error_message
        elif failed_total > 0 or failed_cp_total > 0:
            doc.status = "completed_with_warnings"
            job.status = "completed_with_warnings"
            doc.current_stage = "partial_complete"
            doc.progress_percent = round(min(99.0, (job.processed_pages / max(1, page_count)) * 100.0), 1)
            if failed_total > 0:
                doc.error_message = f"{failed_total} page(s) failed and can be retried."
            else:
                doc.error_message = f"{failed_cp_total} stage checkpoint(s) failed and can be retried."
        elif unique_warnings or warning_total > 0:
            doc.status = "completed_with_warnings"
            job.status = "completed_with_warnings"
            doc.current_stage = "completed"
            doc.progress_percent = 100.0
            doc.error_message = None
        else:
            doc.status = "completed"
            job.status = "completed"
            doc.current_stage = "completed"
            doc.progress_percent = 100.0
            doc.error_message = None

        job.current_stage = doc.current_stage
        job.summary_json = {
            "total_pages": page_count,
            "processed_pages": job.processed_pages,
            "failed_pages": failed_total,
            "warning_pages": warning_total,
            "warnings_count": len(unique_warnings),
            "tables_extracted": db.query(ExtractedTable).filter_by(document_id=document_id).count(),
            "figures_extracted": db.query(ExtractedFigure).filter_by(document_id=document_id).count(),
            "chunks_created": db.query(DocumentChunk).filter_by(document_id=document_id).count(),
        }
        db.commit()
        _log(
            db,
            document_id,
            f"Ingestion finished with status={doc.status} ({job.processed_pages}/{page_count} pages, {duration_ms}ms)",
            job_id=job.id,
            stage="complete",
            details=job.summary_json,
        )
        return job

    def _stage_text_extraction(
        self, db: Session, doc: Document, job: IngestionJob, pdf_path: str, page_number: int, force: bool
    ) -> List[str]:
        cp = _get_or_create_checkpoint(db, doc.id, job.id, page_number, "text_extraction")
        if cp.status == "completed" and not force:
            return []
        t0 = time.monotonic()
        cp.status = "running"
        cp.started_at = _utcnow()
        db.commit()

        try:
            res = self.text_extractor.extract_page(pdf_path, page_number)
            page_img_rel = None
            if res.page_image_bytes:
                page_img_rel = self.storage.save_bytes(
                    res.page_image_bytes, "pages", f"{doc.id}_p{page_number}.png"
                )

            pg = db.query(DocumentPage).filter_by(document_id=doc.id, page_number=page_number).first()
            status_val = "warning" if (res.needs_review or res.warnings) else "completed"
            if res.extraction_method == "ocr_failed":
                status_val = "warning"

            if pg is None:
                pg = DocumentPage(document_id=doc.id, page_number=page_number)
                db.add(pg)
            pg.width = res.width
            pg.height = res.height
            pg.rotation = res.rotation
            pg.is_scanned = res.is_scanned
            pg.extraction_method = res.extraction_method
            pg.confidence_score = res.confidence_score
            pg.raw_text = res.raw_text
            pg.char_count = res.char_count
            pg.status = status_val
            pg.needs_review = res.needs_review
            pg.warnings = res.warnings
            pg.error_message = res.error_message
            pg.blocks_json = res.blocks
            if page_img_rel:
                pg.page_image_path = page_img_rel

            cp.status = "completed"
            cp.completed_at = _utcnow()
            cp.duration_ms = int((time.monotonic() - t0) * 1000)
            cp.error_message = res.error_message
            cp.result_metadata = {"char_count": res.char_count, "method": res.extraction_method, "is_scanned": res.is_scanned}
            db.commit()
            return res.warnings
        except Exception as exc:
            cp.status = "failed"
            cp.retry_count = (cp.retry_count or 0) + 1
            cp.error_message = str(exc)
            cp.duration_ms = int((time.monotonic() - t0) * 1000)
            db.commit()
            raise

    def _stage_table_extraction(
        self, db: Session, doc: Document, job: IngestionJob, pdf_path: str, page_number: int, force: bool
    ) -> List[str]:
        cp = _get_or_create_checkpoint(db, doc.id, job.id, page_number, "table_extraction")
        if cp.status == "completed" and not force:
            return []
        t0 = time.monotonic()
        cp.status = "running"
        cp.started_at = _utcnow()
        db.commit()

        warnings: List[str] = []
        try:
            tables = self.table_extractor.extract_tables_from_page(pdf_path, page_number)
            pg = db.query(DocumentPage).filter_by(document_id=doc.id, page_number=page_number).first()

            # Idempotent replace for this page's tables
            existing_tables = db.query(ExtractedTable).filter_by(document_id=doc.id, page_number=page_number).all()
            for et in existing_tables:
                db.delete(et)
            db.flush()

            for tbl_data in tables:
                warnings.extend(tbl_data.warnings)
                tbl = ExtractedTable(
                    document_id=doc.id,
                    page_id=pg.id if pg else None,
                    page_number=page_number,
                    table_index=tbl_data.table_index,
                    title=tbl_data.title,
                    headers=tbl_data.headers,
                    row_count=len(tbl_data.rows),
                    col_count=len(tbl_data.headers),
                    bbox=tbl_data.bbox,
                    extraction_method=tbl_data.extraction_method,
                    confidence_score=tbl_data.confidence_score,
                    start_page=page_number,
                    end_page=page_number,
                    needs_review=tbl_data.needs_review,
                    warnings=tbl_data.warnings,
                    raw_json=tbl_data.raw_json,
                )
                db.add(tbl)
                db.flush()

                # Persist structured rows & cells for safe SQL querying
                for r_idx, row_vals in enumerate(tbl_data.rows):
                    row_label = row_vals[0] if row_vals else ""
                    tr = TableRow(
                        table_id=tbl.id,
                        document_id=doc.id,
                        page_number=page_number,
                        row_index=r_idx,
                        is_header=False,
                        row_label=row_label[:500] if row_label else None,
                        bbox=tbl_data.bbox,
                        raw_values=row_vals,
                    )
                    db.add(tr)
                    db.flush()

                    for c_idx, raw_val in enumerate(row_vals):
                        header_name = tbl_data.headers[c_idx] if c_idx < len(tbl_data.headers) else f"col_{c_idx}"
                        num_val, unit = parse_numeric_value(raw_val)
                        cell_year = extract_year_from_text(header_name) or extract_year_from_text(tbl_data.title) or doc.fiscal_year
                        cell_bbox = (
                            tbl_data.cell_bboxes[r_idx][c_idx]
                            if r_idx < len(tbl_data.cell_bboxes) and c_idx < len(tbl_data.cell_bboxes[r_idx])
                            else tbl_data.bbox
                        )
                        db.add(TableCell(
                            table_id=tbl.id,
                            row_id=tr.id,
                            document_id=doc.id,
                            page_number=page_number,
                            row_index=r_idx,
                            col_index=c_idx,
                            header_name=header_name[:250] if header_name else None,
                            row_label=row_label[:500] if row_label else None,
                            raw_value=raw_val,
                            numeric_value=num_val,
                            unit=unit,
                            fiscal_year=cell_year,
                            bbox=cell_bbox,
                            confidence_score=tbl_data.confidence_score,
                        ))

            if pg:
                pg.has_tables = len(tables) > 0
            cp.status = "completed"
            cp.completed_at = _utcnow()
            cp.duration_ms = int((time.monotonic() - t0) * 1000)
            cp.result_metadata = {"tables_count": len(tables)}
            db.commit()
            return warnings
        except Exception as exc:
            msg = f"Table extraction failed on page {page_number}: {exc}"
            cp.status = "failed"
            cp.retry_count = (cp.retry_count or 0) + 1
            cp.error_message = msg
            cp.duration_ms = int((time.monotonic() - t0) * 1000)
            db.commit()
            _log(db, doc.id, msg, job_id=job.id, page_number=page_number, stage="table_extraction", level="WARNING")
            return [msg]

    def _stage_figure_extraction(
        self, db: Session, doc: Document, job: IngestionJob, pdf_path: str, page_number: int, force: bool
    ) -> None:
        cp = _get_or_create_checkpoint(db, doc.id, job.id, page_number, "figure_extraction")
        if cp.status == "completed" and not force:
            return
        t0 = time.monotonic()
        cp.status = "running"
        cp.started_at = _utcnow()
        db.commit()

        try:
            pg = db.query(DocumentPage).filter_by(document_id=doc.id, page_number=page_number).first()
            figs = self.figure_extractor.extract_figures_from_page(
                pdf_path=pdf_path,
                document_id=doc.id,
                page_number=page_number,
                page_text=pg.raw_text if pg else "",
                skip_full_page_scan=bool(pg and pg.is_scanned),
            )
            existing = db.query(ExtractedFigure).filter_by(document_id=doc.id, page_number=page_number).all()
            for ef in existing:
                db.delete(ef)
            db.flush()

            for f in figs:
                db.add(ExtractedFigure(
                    document_id=doc.id,
                    page_id=pg.id if pg else None,
                    page_number=page_number,
                    figure_index=f.figure_index,
                    figure_type=f.figure_type,
                    caption=f.caption,
                    reference_label=f.reference_label,
                    image_path=f.image_path,
                    ocr_text=f.ocr_text,
                    bbox=f.bbox,
                    width=f.width,
                    height=f.height,
                    extraction_method=f.extraction_method,
                    confidence_score=f.confidence_score,
                    needs_review=f.needs_review,
                    warnings=f.warnings,
                ))
            if pg:
                pg.has_figures = len(figs) > 0
            cp.status = "completed"
            cp.completed_at = _utcnow()
            cp.duration_ms = int((time.monotonic() - t0) * 1000)
            cp.result_metadata = {"figures_count": len(figs)}
            db.commit()
        except Exception as exc:
            cp.status = "failed"
            cp.retry_count = (cp.retry_count or 0) + 1
            cp.error_message = str(exc)
            cp.duration_ms = int((time.monotonic() - t0) * 1000)
            db.commit()
            _log(db, doc.id, f"Figure extraction error on p.{page_number}: {exc}", job_id=job.id, page_number=page_number, stage="figure_extraction", level="WARNING")

    def _stage_normalization(
        self, db: Session, doc: Document, job: IngestionJob, page_number: int, force: bool
    ) -> None:
        cp = _get_or_create_checkpoint(db, doc.id, job.id, page_number, "normalization")
        if cp.status == "completed" and not force:
            return
        t0 = time.monotonic()
        cp.status = "running"
        cp.started_at = _utcnow()
        db.commit()

        pg = db.query(DocumentPage).filter_by(document_id=doc.id, page_number=page_number).first()
        # Idempotent replace of chunks for this page
        existing_chunks = db.query(DocumentChunk).filter_by(document_id=doc.id, page_number=page_number).all()
        for ec in existing_chunks:
            db.delete(ec)
        db.flush()

        chunk_count = 0
        if pg:
            text_chunks = chunk_page_blocks(
                blocks=pg.blocks_json or [],
                fallback_text=pg.raw_text or "",
                extraction_method=pg.extraction_method,
                confidence_score=pg.confidence_score,
            )
            for tc in text_chunks:
                db.add(DocumentChunk(
                    document_id=doc.id,
                    page_id=pg.id,
                    page_number=page_number,
                    chunk_index=tc.chunk_index,
                    source_type="text",
                    content=tc.content,
                    normalized_content=tc.normalized_content,
                    bbox=tc.bbox,
                    extraction_method=tc.extraction_method,
                    confidence_score=tc.confidence_score,
                    token_count=tc.token_count,
                    metadata_json=tc.metadata_json,
                ))
                chunk_count += 1

        # Add searchable table summary chunks
        tables = db.query(ExtractedTable).filter_by(document_id=doc.id, page_number=page_number).all()
        for t_idx, tbl in enumerate(tables):
            rows_raw = [r.raw_values for r in tbl.rows]
            tbl_text = format_table_as_text(tbl.title, tbl.headers, rows_raw)
            if tbl_text:
                db.add(DocumentChunk(
                    document_id=doc.id,
                    page_id=pg.id if pg else None,
                    page_number=page_number,
                    chunk_index=t_idx,
                    source_type="table",
                    content=tbl_text,
                    normalized_content=tbl_text.lower(),
                    bbox=tbl.bbox,
                    extraction_method=tbl.extraction_method,
                    confidence_score=tbl.confidence_score,
                    token_count=estimate_token_count(tbl_text),
                    table_id=tbl.id,
                    metadata_json={"title": tbl.title, "headers": tbl.headers},
                ))
                chunk_count += 1

        # Add figure caption chunks
        figs = db.query(ExtractedFigure).filter_by(document_id=doc.id, page_number=page_number).all()
        for f_idx, fig in enumerate(figs):
            desc = " - ".join(filter(None, [fig.reference_label, fig.caption, fig.ocr_text]))
            if desc:
                db.add(DocumentChunk(
                    document_id=doc.id,
                    page_id=pg.id if pg else None,
                    page_number=page_number,
                    chunk_index=f_idx,
                    source_type="figure",
                    content=desc,
                    normalized_content=desc.lower(),
                    bbox=fig.bbox,
                    extraction_method=fig.extraction_method,
                    confidence_score=fig.confidence_score,
                    token_count=estimate_token_count(desc),
                    figure_id=fig.id,
                    metadata_json={"figure_type": fig.figure_type, "reference_label": fig.reference_label},
                ))
                chunk_count += 1

        cp.status = "completed"
        cp.completed_at = _utcnow()
        cp.duration_ms = int((time.monotonic() - t0) * 1000)
        cp.result_metadata = {"chunks_count": chunk_count}
        db.commit()

    def _stage_embedding(
        self, db: Session, doc: Document, job: IngestionJob, page_number: int, force: bool
    ) -> int:
        cp = _get_or_create_checkpoint(db, doc.id, job.id, page_number, "embedding")
        if cp.status == "completed" and not force:
            return 0
        t0 = time.monotonic()
        cp.status = "running"
        cp.started_at = _utcnow()
        db.commit()

        chunks = (
            db.query(DocumentChunk)
            .filter_by(document_id=doc.id, page_number=page_number)
            .order_by(DocumentChunk.source_type, DocumentChunk.chunk_index)
            .all()
        )
        if not chunks:
            cp.status = "completed"
            cp.completed_at = _utcnow()
            cp.duration_ms = int((time.monotonic() - t0) * 1000)
            cp.result_metadata = {"embedded_count": 0}
            db.commit()
            return 0

        provider = get_embedding_provider()
        # Guard against silently mixing incompatible embedding models/dimensions
        if doc.embedding_dimension and doc.embedding_dimension != provider.embedding_dimension:
            msg = (
                f"Document indexed with dimension {doc.embedding_dimension} ({doc.embedding_model}); "
                f"refusing to mix with {provider.embedding_model} ({provider.embedding_dimension})."
            )
            cp.status = "failed"
            cp.retry_count = (cp.retry_count or 0) + 1
            cp.error_message = msg
            cp.duration_ms = int((time.monotonic() - t0) * 1000)
            db.commit()
            raise EmbeddingProviderMismatchError(msg)

        texts = [c.content for c in chunks]
        try:
            emb_res = provider.embed(texts)
            for chunk, vec in zip(chunks, emb_res.vectors):
                chunk.embedding = vec
                chunk.embedding_model = emb_res.model
                chunk.embedding_dimension = emb_res.dimension
            doc.embedding_model = emb_res.model
            doc.embedding_dimension = emb_res.dimension

            record_api_usage(
                db,
                provider=emb_res.provider,
                operation="embed",
                model=emb_res.model,
                total_tokens=emb_res.total_tokens,
                prompt_tokens=emb_res.total_tokens,
                latency_ms=emb_res.latency_ms,
                success=True,
                retry_count=emb_res.retries,
                document_id=doc.id,
            )

            cp.status = "completed"
            cp.completed_at = _utcnow()
            cp.duration_ms = int((time.monotonic() - t0) * 1000)
            cp.result_metadata = {"embedded_count": len(chunks), "tokens": emb_res.total_tokens}
            db.commit()
            return emb_res.total_tokens
        except Exception as exc:
            record_api_usage(
                db,
                provider=provider.provider_name,
                operation="embed",
                model=provider.embedding_model,
                latency_ms=int((time.monotonic() - t0) * 1000),
                success=False,
                document_id=doc.id,
                error_message=str(exc),
            )
            cp.status = "failed"
            cp.retry_count = (cp.retry_count or 0) + 1
            cp.error_message = str(exc)
            cp.duration_ms = int((time.monotonic() - t0) * 1000)
            db.commit()
            raise

    def _stage_multi_page_table_merge(self, db: Session, doc: Document, job: IngestionJob) -> List[str]:
        cp = _get_or_create_checkpoint(db, doc.id, job.id, 0, "multi_page_table_merge")
        t0 = time.monotonic()
        warnings: List[str] = []
        tables = (
            db.query(ExtractedTable)
            .filter_by(document_id=doc.id)
            .order_by(ExtractedTable.page_number, ExtractedTable.table_index)
            .all()
        )
        for i in range(1, len(tables)):
            prev_t = tables[i - 1]
            curr_t = tables[i]
            # Only inspect first table on next page vs last table on previous page
            if curr_t.table_index != 0:
                continue
            is_cont, conf, uncertain = evaluate_table_continuation(
                prev_headers=prev_t.headers or [],
                prev_col_count=prev_t.col_count,
                prev_title=prev_t.title,
                curr_headers=curr_t.headers or [],
                curr_col_count=curr_t.col_count,
                curr_title=curr_t.title,
                curr_page=curr_t.page_number,
                prev_page=prev_t.page_number,
            )
            if is_cont:
                root_id = prev_t.parent_table_id or prev_t.id
                curr_t.parent_table_id = root_id
                curr_t.is_continuation = True
                curr_t.continuation_confidence = conf
                curr_t.continuation_uncertain = False
                curr_t.start_page = prev_t.start_page or prev_t.page_number
                root_tbl = db.query(ExtractedTable).filter_by(id=root_id).first()
                if root_tbl:
                    root_tbl.end_page = max(root_tbl.end_page or root_tbl.page_number, curr_t.page_number)
                _log(
                    db,
                    doc.id,
                    f"Linked multi-page table continuation: page {curr_t.page_number} -> parent table on page {prev_t.page_number} (conf={conf})",
                    job_id=job.id,
                    page_number=curr_t.page_number,
                    stage="multi_page_table_merge",
                )
            elif uncertain:
                curr_t.continuation_uncertain = True
                curr_t.continuation_confidence = conf
                curr_t.needs_review = True
                msg = (
                    f"Uncertain multi-page table continuation between page {prev_t.page_number} "
                    f"and page {curr_t.page_number} (conf={conf}); flagged for review rather than silently merging."
                )
                curr_t.warnings = list(set((curr_t.warnings or []) + [msg]))
                warnings.append(msg)

        cp.status = "completed"
        cp.completed_at = _utcnow()
        cp.duration_ms = int((time.monotonic() - t0) * 1000)
        db.commit()
        return warnings
