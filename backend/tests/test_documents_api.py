"""Tests for document upload, validation, duplicate detection, listing, and deletion."""


def test_health_endpoint(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"


def test_upload_and_duplicate_detection(client, sample_pdf_bytes):
    r1 = client.post(
        "/api/v1/documents/upload",
        files={"file": ("testcorp_2024.pdf", sample_pdf_bytes, "application/pdf")},
        data={"company_name": "TestCorp", "fiscal_year": "2024"},
    )
    assert r1.status_code == 201
    d1 = r1.json()
    assert d1["duplicate"] is False
    assert d1["status"] in ("completed", "completed_with_warnings")
    doc_id = d1["document_id"]

    # Upload exact same PDF again -> idempotent duplicate response
    r2 = client.post(
        "/api/v1/documents/upload",
        files={"file": ("testcorp_copy.pdf", sample_pdf_bytes, "application/pdf")},
    )
    assert r2.status_code == 201
    d2 = r2.json()
    assert d2["duplicate"] is True
    assert d2["document_id"] == doc_id

    # Verify detail endpoint returns pages, tables, checkpoints
    detail = client.get(f"/api/v1/documents/{doc_id}")
    assert detail.status_code == 200
    dd = detail.json()
    assert dd["page_count"] == 2
    assert len(dd["tables"]) >= 1
    assert len(dd["checkpoints"]) >= 5


def test_invalid_file_type_rejected(client):
    r = client.post(
        "/api/v1/documents/upload",
        files={"file": ("notes.txt", b"hello world", "text/plain")},
    )
    assert r.status_code == 400


def test_fake_pdf_signature_rejected(client):
    r = client.post(
        "/api/v1/documents/upload",
        files={"file": ("fake.pdf", b"NOT A REAL PDF FILE", "application/pdf")},
    )
    assert r.status_code == 400
