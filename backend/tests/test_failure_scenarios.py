"""Tests for citation verification, numeric accuracy, and failure scenarios."""

import pytest

from app.models import Document, ProcessingCheckpoint
from app.services.ai_provider import EmbeddingProviderMismatchError, MockAIProvider
from app.services.citation_verifier import CitationVerifier, deterministic_margin, deterministic_yoy_change
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.table_extractor import evaluate_table_continuation, parse_numeric_value
from app.storage import compute_sha256


def test_parse_numeric_value():
    assert parse_numeric_value("$15,500") == (15500.0, "USD")
    assert parse_numeric_value("(1,250.5)") == (-1250.5, None)
    assert parse_numeric_value("24.0%") == (24.0, "%")
    assert parse_numeric_value("N/A") == (None, None)


def test_deterministic_calculations():
    diff, pct, method = deterministic_yoy_change(1000.0, 1250.0)
    assert diff == 250.0
    assert pct == 25.0
    assert "1,250.00" in method

    margin, m_method = deterministic_margin(300.0, 1200.0)
    assert margin == 25.0
    assert "25.00%" in m_method


def test_multi_page_table_continuation_detection():
    is_cont, conf, uncertain = evaluate_table_continuation(
        prev_headers=["Line Item", "FY 2023", "FY 2024"],
        prev_col_count=3,
        prev_title="Table 1: Financials",
        curr_headers=["Line Item", "FY 2023", "FY 2024"],
        curr_col_count=3,
        curr_title="Table 1 (continued)",
        curr_page=3,
        prev_page=2,
    )
    assert is_cont is True
    assert uncertain is False
    assert conf >= 0.85

    # Uncertain continuation should NOT silently merge
    is_cont2, _conf2, uncertain2 = evaluate_table_continuation(
        prev_headers=["A", "B", "C"],
        prev_col_count=3,
        prev_title="Table 2",
        curr_headers=["X", "Y", "Z"],
        curr_col_count=3,
        curr_title="Table 2 (continued)",
        curr_page=5,
        prev_page=4,
    )
    assert is_cont2 is False
    assert uncertain2 is True


def test_corrupted_pdf_handled_gracefully(db_session, tmp_storage):
    bad_bytes = b"%PDF-1.4\ncorrupted-junk-bytes"
    sha = compute_sha256(bad_bytes)
    rel = tmp_storage.save_bytes(bad_bytes, "uploads", f"{sha[:16]}_corrupt.pdf")
    doc = Document(
        filename="corrupt.pdf",
        original_filename="corrupt.pdf",
        file_path=rel,
        file_hash=sha,
        file_size_bytes=len(bad_bytes),
        status="queued",
    )
    db_session.add(doc)
    db_session.commit()
    pipeline = IngestionPipeline(storage=tmp_storage)
    job = pipeline.run(db_session, doc.id)
    assert job.status == "failed"
    assert "corrupted" in (job.error_message or "").lower()


def test_embedding_dimension_mismatch_blocked(db_session, tmp_storage, sample_pdf_bytes, monkeypatch):
    sha = compute_sha256(sample_pdf_bytes)
    rel = tmp_storage.save_bytes(sample_pdf_bytes, "uploads", f"{sha[:16]}_dim.pdf")
    doc = Document(
        filename="dim.pdf",
        original_filename="dim.pdf",
        file_path=rel,
        file_hash=sha,
        file_size_bytes=len(sample_pdf_bytes),
        status="queued",
        embedding_model="other-model",
        embedding_dimension=1536,  # Incompatible with default 768
    )
    db_session.add(doc)
    db_session.commit()
    pipeline = IngestionPipeline(storage=tmp_storage)
    pipeline.run(db_session, doc.id)
    failed_emb_cp = db_session.query(ProcessingCheckpoint).filter_by(
        document_id=doc.id, stage="embedding", status="failed"
    ).first()
    assert failed_emb_cp is not None
    assert "dimension" in (failed_emb_cp.error_message or "").lower()


def test_invalid_citation_and_wrong_number_rejected(client, sample_pdf_bytes, db_session):
    upload = client.post(
        "/api/v1/documents/upload",
        files={"file": ("cite_test.pdf", sample_pdf_bytes, "application/pdf")},
        data={"company_name": "TestCorp", "fiscal_year": "2024"},
    )
    doc_id = upload.json()["document_id"]
    verifier = CitationVerifier()

    # Non-existent document
    r1 = verifier.verify_citation(db_session, "non-existent-id", 1, "some text", "claim")
    assert r1.verified is False
    assert r1.status == "rejected"

    # Non-existent page
    r2 = verifier.verify_citation(db_session, doc_id, 99, "some text", "claim")
    assert r2.verified is False
    assert r2.status == "rejected"

    # Fabricated number contradicting evidence
    r3 = verifier.verify_citation(
        db_session,
        doc_id,
        1,
        "Total revenue reached $1,200 million in 2024.",
        "Total revenue reached $99,999 million in 2024.",
    )
    assert r3.verified is False
    assert r3.status == "rejected"

    # Correct claim grounded in evidence
    r4 = verifier.verify_citation(
        db_session,
        doc_id,
        1,
        "Total revenue reached $1,200 million in 2024.",
        "TestCorp revenue reached $1,200 million in 2024.",
    )
    assert r4.verified is True
    assert r4.status == "verified"


def test_prose_layout_rejected_as_false_table():
    from app.services.table_extractor import TableExtractor
    extractor = TableExtractor()
    prose_rows = [
        [
            "Total revenue reached $1,200 million in fiscal year 2024. Supply chain risks remain elevated.",
            "Cybersecurity risks include ransomware attacks and unauthorized access to cloud APIs.",
        ],
        [
            "Operating cost factors include raw silicon and copper prices across global markets.",
            "Management reviews all risk exposures quarterly with the audit committee.",
        ],
    ]
    assert extractor._looks_like_prose_layout(prose_rows) is True

    real_table = [
        ["Line Item", "FY 2023", "FY 2024"],
        ["Total Revenue", "$1,000", "$1,200"],
        ["Operating Income", "$200", "$300"],
    ]
    assert extractor._looks_like_prose_layout(real_table) is False

    # Regression: pdfplumber text strategy slicing two-column prose mid-word into fake columns
    chopped_prose = [
        ["GreenGrid", "Energy · Fo", "rm 10-K Ann", "ual Report (FY", "2024)"],
        ["Item 1. Business O", "verview & Item 1A.", "Risk Factors (Two-Col", "umn Layout)", ""],
        ["reached $10,580 m", "illion compared wit", "h $9,200 million", "telemetry, SCADA intrusi", "on attempts"],
        ["Operating cost fact", "ors include raw sili", "con and copper", "Operating income was $", "2,116 million"],
    ]
    assert extractor._looks_like_prose_layout(chopped_prose) is True


def test_worker_tasks_do_not_double_bind():
    from app.workers import tasks
    assert hasattr(tasks, "_execute_ingestion")
    assert callable(tasks.ingest_document_task)
    assert callable(tasks.retry_document_pages_task)


def test_gemini_ocr_missing_key_flagged_gracefully(monkeypatch):
    import io
    from PIL import Image
    from app.config import get_settings
    from app.services.ocr_service import OCRService

    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()
    try:
        img = Image.new("RGB", (60, 30), "white")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        res = OCRService(provider="gemini").extract_from_image_bytes(buf.getvalue(), 612.0, 792.0)
        assert res.succeeded is False
        assert res.method == "ocr_gemini"
        assert any("GEMINI_API_KEY" in w for w in res.warnings)
    finally:
        get_settings.cache_clear()


def test_gemini_embed_content_wrapping_dim_and_count_check():
    from types import SimpleNamespace
    import pytest
    from app.services.ai_provider import GeminiAIProvider

    captured = {}

    class FakeModels:
        def embed_content(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(
                embeddings=[
                    SimpleNamespace(values=[0.1] * 768),
                    SimpleNamespace(values=[0.2] * 768),
                ]
            )

    provider = GeminiAIProvider.__new__(GeminiAIProvider)
    provider.provider_name = "gemini"
    provider.embedding_model = "gemini-embedding-2"
    provider.embedding_dimension = 768
    provider.max_retries = 0
    provider.base_delay = 0.0
    provider._client = SimpleNamespace(models=FakeModels())

    res = provider.embed(["first chunk", "second chunk"])
    assert res.dimension == 768
    assert len(res.vectors) == 2
    assert len(res.vectors[0]) == 768
    assert captured["model"] == "gemini-embedding-2"
    assert captured["config"].output_dimensionality == 768
    assert len(captured["contents"]) == 2
    assert captured["contents"][0].parts[0].text == "first chunk"

    # Count mismatch must raise loudly instead of silently misaligning chunks
    class ShortModels:
        def embed_content(self, **_kwargs):
            return SimpleNamespace(embeddings=[SimpleNamespace(values=[0.1] * 768)])

    provider._client = SimpleNamespace(models=ShortModels())
    with pytest.raises(RuntimeError, match="count mismatch"):
        provider.embed(["first chunk", "second chunk"])
