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
