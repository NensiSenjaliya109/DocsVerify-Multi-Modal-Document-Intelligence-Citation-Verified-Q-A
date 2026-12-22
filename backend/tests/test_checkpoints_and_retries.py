"""Tests for checkpoint recovery, partial failure preservation, and idempotent retries."""

from app.models import Document, DocumentPage, IngestionJob, ProcessingCheckpoint
from app.services.ingestion_pipeline import IngestionPipeline
from app.storage import compute_sha256


def test_checkpoint_resume_from_failed_page(db_session, tmp_storage, sample_pdf_bytes):
    sha = compute_sha256(sample_pdf_bytes)
    rel = tmp_storage.save_bytes(sample_pdf_bytes, "uploads", f"{sha[:16]}_resume.pdf")
    doc = Document(
        filename="resume.pdf",
        original_filename="resume.pdf",
        file_path=rel,
        file_hash=sha,
        file_size_bytes=len(sample_pdf_bytes),
        company_name="TestCorp",
        status="queued",
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)

    pipeline = IngestionPipeline(storage=tmp_storage)
    # Fail deliberately on page 2 -> page 1 must succeed and be preserved
    job1 = pipeline.run(db_session, doc.id, fail_on_page=2)
    assert job1.status == "completed_with_warnings"
    assert job1.failed_pages == 1

    p1 = db_session.query(DocumentPage).filter_by(document_id=doc.id, page_number=1).first()
    assert p1 is not None
    assert p1.status in ("completed", "warning")

    cp1 = db_session.query(ProcessingCheckpoint).filter_by(
        document_id=doc.id, page_number=1, stage="text_extraction"
    ).first()
    cp2 = db_session.query(ProcessingCheckpoint).filter_by(
        document_id=doc.id, page_number=2, stage="text_extraction"
    ).first()
    assert cp1.status == "completed"
    assert cp2.status == "failed"

    # Resume ONLY page 2 without force -> completes cleanly
    job2 = pipeline.run(db_session, doc.id, target_pages=[2], force=False)
    assert job2.failed_pages == 0
    cp2_after = db_session.query(ProcessingCheckpoint).filter_by(
        document_id=doc.id, page_number=2, stage="text_extraction"
    ).first()
    assert cp2_after.status == "completed"
