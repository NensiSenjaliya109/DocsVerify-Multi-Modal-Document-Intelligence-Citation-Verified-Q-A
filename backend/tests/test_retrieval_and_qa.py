"""End-to-end Q&A, hybrid retrieval, refusal, and monitoring tests."""


def test_qa_workflow_and_monitoring(client, sample_pdf_bytes):
    up = client.post(
        "/api/v1/documents/upload",
        files={"file": ("qa_report.pdf", sample_pdf_bytes, "application/pdf")},
        data={"company_name": "TestCorp", "fiscal_year": "2024"},
    )
    assert up.status_code == 201

    # 1. Numerical query
    r_rev = client.post("/api/v1/qa/ask", json={"question": "What was TestCorp revenue for 2024?"})
    assert r_rev.status_code == 200
    d_rev = r_rev.json()
    assert d_rev["insufficient_evidence"] is False
    assert len(d_rev["citations"]) > 0
    assert "1,200" in d_rev["answer"]

    # 2. Semantic query
    r_risk = client.post("/api/v1/qa/ask", json={"question": "What are the supply chain risks?"})
    assert r_risk.status_code == 200
    d_risk = r_risk.json()
    assert d_risk["insufficient_evidence"] is False
    assert "semiconductor" in d_risk["answer"].lower()

    # 3. Unanswerable / absent question must refuse
    r_abs = client.post("/api/v1/qa/ask", json={"question": "What was the weather in Tokyo yesterday?"})
    assert r_abs.status_code == 200
    d_abs = r_abs.json()
    assert d_abs["insufficient_evidence"] is True
    assert d_abs["question_type"] == "unanswerable"

    # 4. Monitoring overview returns live backend counts
    mon = client.get("/api/v1/monitoring/overview")
    assert mon.status_code == 200
    md = mon.json()
    assert md["total_documents"] >= 1
    assert md["total_queries"] >= 3
    assert md["total_tables_extracted"] >= 1
    assert "failure_rate_percent" in md

    # 5. Missing-year trap must refuse instead of substituting 2024 data
    r_yr = client.post("/api/v1/qa/ask", json={"question": "What was TestCorp revenue in 2029?"})
    assert r_yr.status_code == 200
    assert r_yr.json()["insufficient_evidence"] is True

    # 6. Unknown-company trap must refuse instead of returning another company's data
    r_co = client.post("/api/v1/qa/ask", json={"question": "What was QuantumHelix Corp total revenue in 2024?"})
    assert r_co.status_code == 200
    assert r_co.json()["insufficient_evidence"] is True

    # 7. SSE streaming Q&A endpoint emits status, token, citation, and done events
    r_stream = client.post("/api/v1/qa/ask/stream", json={"question": "What was TestCorp revenue for 2024?"})
    assert r_stream.status_code == 200
    assert "text/event-stream" in r_stream.headers.get("content-type", "")
    body = r_stream.text
    assert "event: status" in body
    assert "event: token" in body
    assert "event: citation" in body
    assert "event: done" in body
    assert "1,200" in body


def test_generic_summary_prompt_returns_verified_overview(client, sample_pdf_bytes):
    up = client.post(
        "/api/v1/documents/upload",
        files={"file": ("summary_test.pdf", sample_pdf_bytes, "application/pdf")},
        data={"company_name": "TestCorp", "fiscal_year": "2024"},
    )
    assert up.status_code == 201
    doc_id = up.json()["document_id"]

    r = client.post(
        "/api/v1/qa/ask",
        json={"question": "Summarize the key details of this document", "document_ids": [doc_id]},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["insufficient_evidence"] is False
    assert len(data["citations"]) > 0


def test_vector_retrieval_falls_back_when_embed_fails(client, sample_pdf_bytes, monkeypatch):
    up = client.post(
        "/api/v1/documents/upload",
        files={"file": ("fallback_test.pdf", sample_pdf_bytes, "application/pdf")},
        data={"company_name": "TestCorp", "fiscal_year": "2024"},
    )
    assert up.status_code == 201

    class FailingEmbedProvider:
        def embed(self, _texts):
            raise RuntimeError("Simulated Gemini embed API 404/quota error")

    monkeypatch.setattr("app.services.retrieval.get_embedding_provider", lambda: FailingEmbedProvider())

    r = client.post("/api/v1/qa/ask", json={"question": "What are the supply chain risks?"})
    assert r.status_code == 200
    data = r.json()
    assert data["insufficient_evidence"] is False
    assert "semiconductor" in data["answer"].lower()


def test_cors_origins_strips_trailing_slashes(monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv(
        "ALLOWED_ORIGINS",
        "https://docsverify-multi-modal-document-intelligence-citation-veri.nensisenjaliya66.workers.dev/ , http://localhost:5173/",
    )
    get_settings.cache_clear()
    try:
        origins = get_settings().cors_origins
        assert origins == [
            "https://docsverify-multi-modal-document-intelligence-citation-veri.nensisenjaliya66.workers.dev",
            "http://localhost:5173",
        ]
    finally:
        get_settings.cache_clear()


def test_embedding_column_exposes_pgvector_cosine_distance():
    from app.models import DocumentChunk, HAS_PGVECTOR

    if HAS_PGVECTOR:
        assert hasattr(DocumentChunk.embedding, "cosine_distance")
        expr = DocumentChunk.embedding.cosine_distance([0.1] * 768)
        assert expr is not None
