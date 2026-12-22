"""Pytest fixtures providing isolated test database, storage, and FastAPI TestClient."""

import io
import os
import sys
import tempfile
from pathlib import Path

import fitz
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["CELERY_TASK_ALWAYS_EAGER"] = "true"
os.environ["LLM_PROVIDER"] = "mock"
os.environ["EMBEDDING_PROVIDER"] = "mock"
os.environ["OCR_PROVIDER"] = "none"

from app.database import Base, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.storage import LocalFileStorage  # noqa: E402


@pytest.fixture()
def tmp_storage(tmp_path):
    return LocalFileStorage(base_dir=tmp_path / "storage")


@pytest.fixture()
def db_session(tmp_path):
    db_file = tmp_path / "test_docuverify.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    import app.models  # noqa: F401
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def client(db_session, tmp_path, monkeypatch):
    def override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "storage"))
    from app.config import get_settings
    get_settings.cache_clear()
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()
    get_settings.cache_clear()


@pytest.fixture()
def sample_pdf_bytes() -> bytes:
    """Create a realistic 2-page PDF with narrative text and a bordered financial table."""
    doc = fitz.open()
    p1 = doc.new_page(width=612, height=792)
    p1.insert_text((48, 60), "TestCorp FY 2024 Annual Report", fontsize=14, fontname="hebo")
    p1.insert_textbox(
        fitz.Rect(48, 90, 564, 400),
        "TestCorp faces supply chain risks including single-source semiconductor suppliers and shipping delays. "
        "Cybersecurity risks include ransomware attacks and phishing campaigns. "
        "Operating cost factors include cloud infrastructure expenses and engineering compensation. "
        "Total revenue reached $1,200 million in 2024 compared to $1,000 million in 2023.",
        fontsize=10,
    )
    p2 = doc.new_page(width=612, height=792)
    p2.insert_text((48, 60), "Table 1: Financial Summary ($ in millions)", fontsize=11, fontname="hebo")
    rows = [
        ["Line Item", "FY 2023", "FY 2024"],
        ["Total Revenue", "$1,000", "$1,200"],
        ["Research and Development", "$150", "$200"],
        ["Operating Income", "$200", "$300"],
        ["Operating Margin", "20.0%", "25.0%"],
    ]
    col_w = [220, 110, 110]
    for r_i, row in enumerate(rows):
        y0 = 85 + r_i * 26
        x = 48
        for c_i, val in enumerate(row):
            rect = fitz.Rect(x, y0, x + col_w[c_i], y0 + 26)
            p2.draw_rect(rect, color=(0.3, 0.3, 0.3), width=0.8)
            p2.insert_textbox(fitz.Rect(x + 4, y0 + 4, x + col_w[c_i] - 4, y0 + 24), val, fontsize=9)
            x += col_w[c_i]
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    return buf.getvalue()
