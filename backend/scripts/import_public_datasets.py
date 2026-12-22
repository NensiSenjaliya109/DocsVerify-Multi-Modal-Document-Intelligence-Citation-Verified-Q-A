"""Fetch real S&P 500 SEC 10-K filings from Hugging Face (jlohding/sp500-edgar-10k),
render them into clean multi-page PDFs with structured tables, and ingest them
into the local DocuVerify database for immediate UI inspection and Q&A testing.

Source dataset (cited in Assignment 3):
  https://huggingface.co/datasets/jlohding/sp500-edgar-10k

Note:
- TeraflopAI/SEC-EDGAR exceeded the HF Datasets Server scan limit (HTTP 422).
- ajimeno/PubTabNet returned an upstream HF builder error (HTTP 501).
- nielsr/docvqa is gated/requires authentication (HTTP 401).
"""

import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional

import fitz  # PyMuPDF
import httpx

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
OUT_DIR = ROOT_DIR / "sample_docs" / "public_datasets"
sys.path.insert(0, str(BACKEND_DIR))

from app.database import SessionLocal, init_db
from app.models import Document, IngestionJob
from app.services.ingestion_pipeline import IngestionPipeline
from app.storage import LocalFileStorage, compute_sha256

HF_API_URL = "https://datasets-server.huggingface.co/rows"
DATASET_ID = "jlohding/sp500-edgar-10k"
TARGET_COUNT = 5


def _clean_text(raw: Optional[str], max_chars: int = 3200) -> str:
    if not raw:
        return ""
    txt = str(raw).replace("\r\n", "\n").replace("\r", "\n")
    # Replace Unicode punctuation/bullets unsupported by PyMuPDF built-in Helvetica font
    replacements = {
        "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"',
        "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",
        "\u2013": "-", "\u2014": " - ", "\u2015": " - ", "\u2212": "-",
        "\u2022": "- ", "\u25cf": "- ", "\u25aa": "- ", "\u25a0": "- ", "\u00b7": "- ",
        "\uf0b7": "- ", "\uf0a7": "- ", "\u2026": "...",
        "\u00a0": " ", "\u200b": "", "\ufeff": "", "\t": " ",
        "\u00ae": "(R)", "\u2122": "(TM)", "\u00a9": "(C)",
    }
    for bad, good in replacements.items():
        txt = txt.replace(bad, good)
    # Strip any remaining non-WinAnsi/non-Latin1 glyphs that render as '?' in Helvetica
    txt = "".join(ch if (ord(ch) < 128 or ch in "\n") else " " for ch in txt)
    txt = re.sub(r"[ ]{2,}", " ", txt)
    txt = re.sub(r"\n{3,}", "\n\n", txt).strip()
    if len(txt) > max_chars:
        cut = txt[:max_chars]
        # Cut cleanly at sentence or whitespace boundary
        last_period = cut.rfind(". ")
        if last_period > max_chars * 0.6:
            cut = cut[: last_period + 1]
        else:
            cut = cut.rsplit(" ", 1)[0] + "..."
        txt = cut
    return txt


def _safe_filename(company: str, year: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", company).strip("_")[:50]
    return f"EDGAR_{slug}_10K_{year}.pdf"


def _fmt_num(val, suffix: str = "", pct: bool = False) -> str:
    if val is None or val == "":
        return "N/A"
    try:
        f = float(val)
        if pct:
            return f"{f * 100:.2f}%"
        if abs(f) >= 1_000_000_000:
            return f"${f / 1_000_000_000:,.2f}B"
        if abs(f) >= 1_000_000:
            return f"${f / 1_000_000:,.2f}M"
        return f"{f:,.4f}{suffix}"
    except (TypeError, ValueError):
        return str(val)


def _draw_table(
    page: fitz.Page,
    x0: float,
    y0: float,
    col_widths: List[float],
    row_height: float,
    rows: List[List[str]],
) -> None:
    total_w = sum(col_widths)
    for r_idx, row in enumerate(rows):
        ry0 = y0 + r_idx * row_height
        ry1 = ry0 + row_height
        if r_idx == 0:
            page.draw_rect(
                fitz.Rect(x0, ry0, x0 + total_w, ry1),
                color=(0.2, 0.25, 0.35),
                fill=(0.90, 0.93, 0.98),
                width=0.8,
            )
        cx = x0
        for c_idx, val in enumerate(row):
            cw = col_widths[c_idx]
            page.draw_rect(fitz.Rect(cx, ry0, cx + cw, ry1), color=(0.35, 0.4, 0.5), width=0.7)
            page.insert_textbox(
                fitz.Rect(cx + 5, ry0 + 4, cx + cw - 5, ry1 - 2),
                str(val),
                fontsize=8.8 if r_idx > 0 else 9.2,
                fontname="hebo" if r_idx == 0 else "helv",
                color=(0.1, 0.12, 0.18),
            )
            cx += cw


def _write_filing_pdf(row: Dict, out_path: Path) -> Dict:
    company = str(row.get("company") or "Unknown Company").strip()
    cik = str(row.get("cik") or "N/A").strip()
    sic = str(row.get("sic") or "N/A").strip()
    date_raw = str(row.get("date") or "").split("T")[0] or "unknown"
    year_str = date_raw[:4] if re.match(r"^\d{4}", date_raw) else "N/A"

    item_1 = _clean_text(row.get("item_1"), 3200)
    item_1a = _clean_text(row.get("item_1A"), 4500)
    item_7 = _clean_text(row.get("item_7"), 3400)
    item_8 = _clean_text(row.get("item_8"), 3000)

    # Split Item 1A across page 1 (right column) and page 4 (full continuation)
    item_1a_p1 = item_1a[:1650]
    if len(item_1a) > 1650 and " " in item_1a_p1:
        item_1a_p1 = item_1a_p1.rsplit(" ", 1)[0]
    item_1a_p4 = item_1a[len(item_1a_p1):].strip()

    doc = fitz.open()

    # --- Page 1: Cover + Two-Column Business & Risk Factors ---
    p1 = doc.new_page(width=612, height=792)
    p1.insert_text((42, 48), f"{company} — SEC Form 10-K", fontsize=14, fontname="hebo", color=(0.1, 0.15, 0.3))
    p1.insert_text(
        (42, 66),
        f"CIK: {cik}   |   SIC: {sic}   |   Filing Date: {date_raw}   |   Source: huggingface.co/datasets/{DATASET_ID}",
        fontsize=8.2,
        fontname="helv",
        color=(0.35, 0.4, 0.5),
    )
    p1.draw_line((42, 74), (570, 74), color=(0.6, 0.65, 0.75), width=1)

    p1.insert_text((42, 92), "Item 1. Business Overview", fontsize=10, fontname="hebo", color=(0.12, 0.16, 0.32))
    p1.insert_textbox(
        fitz.Rect(42, 98, 296, 750),
        item_1 or "No Item 1 text present in dataset row.",
        fontsize=8.5,
        fontname="helv",
        lineheight=1.25,
    )

    p1.insert_text((314, 92), "Item 1A. Risk Factors", fontsize=10, fontname="hebo", color=(0.12, 0.16, 0.32))
    p1.insert_textbox(
        fitz.Rect(314, 98, 570, 750),
        item_1a_p1 or "No Item 1A text present in dataset row.",
        fontsize=8.5,
        fontname="helv",
        lineheight=1.25,
    )

    # --- Page 2: Structured Filing & Market Metrics Table + Item 7 MD&A ---
    p2 = doc.new_page(width=612, height=792)
    p2.insert_text((42, 48), f"{company} — Filing Metrics & Item 7 MD&A", fontsize=13, fontname="hebo", color=(0.1, 0.15, 0.3))
    p2.insert_text((42, 74), "Table 1: Official SEC Filing Metadata & Market Performance Metrics", fontsize=9.8, fontname="hebo")

    metrics_rows = [
        ["Metric / Field", "Value", "Source Field"],
        ["Company Name", company, "company"],
        ["CIK Identifier", cik, "cik"],
        ["SIC Code", sic, "sic"],
        ["Filing Date", date_raw, "date"],
        ["Market Capitalization", _fmt_num(row.get("mkt_cap")), "mkt_cap"],
        ["Annual Return (ret)", _fmt_num(row.get("ret"), pct=True), "ret"],
        ["1-Day Post-Filing Return", _fmt_num(row.get("1_day_return"), pct=True), "1_day_return"],
        ["20-Day Post-Filing Return", _fmt_num(row.get("20_day_return"), pct=True), "20_day_return"],
        ["60-Day Post-Filing Return", _fmt_num(row.get("60_day_return"), pct=True), "60_day_return"],
        ["252-Day Post-Filing Return", _fmt_num(row.get("252_day_return"), pct=True), "252_day_return"],
    ]
    _draw_table(p2, 42, 84, [210, 175, 140], 24, metrics_rows)

    p2.insert_text((42, 376), "Item 7. Management's Discussion and Analysis (Excerpt)", fontsize=10.5, fontname="hebo", color=(0.12, 0.16, 0.32))
    p2.insert_textbox(
        fitz.Rect(42, 386, 570, 750),
        item_7 or "No Item 7 text present in dataset row.",
        fontsize=8.6,
        fontname="helv",
        lineheight=1.28,
    )

    # --- Page 3: Item 8 Financial Statements Excerpt ---
    p3 = doc.new_page(width=612, height=792)
    p3.insert_text((42, 48), f"{company} — Item 8. Financial Statements (Excerpt)", fontsize=13, fontname="hebo", color=(0.1, 0.15, 0.3))
    p3.draw_line((42, 58), (570, 58), color=(0.6, 0.65, 0.75), width=1)
    p3.insert_textbox(
        fitz.Rect(42, 72, 570, 750),
        item_8 or "No Item 8 text present in dataset row.",
        fontsize=8.6,
        fontname="helv",
        lineheight=1.28,
    )

    # --- Page 4: Item 1A Risk Factors Continued ---
    p4 = doc.new_page(width=612, height=792)
    p4.insert_text((42, 48), f"{company} — Item 1A. Risk Factors (Continued)", fontsize=13, fontname="hebo", color=(0.1, 0.15, 0.3))
    p4.draw_line((42, 58), (570, 58), color=(0.6, 0.65, 0.75), width=1)
    p4.insert_textbox(
        fitz.Rect(42, 72, 570, 720),
        item_1a_p4 or "End of Item 1A excerpt from source dataset.",
        fontsize=8.8,
        fontname="helv",
        lineheight=1.3,
    )
    p4.insert_text(
        (42, 758),
        f"Data Attribution: Public SEC EDGAR Form 10-K filing retrieved from Hugging Face dataset {DATASET_ID}.",
        fontsize=7.8,
        fontname="helv",
        color=(0.4, 0.45, 0.55),
    )

    doc.save(str(out_path))
    doc.close()

    return {
        "filename": out_path.name,
        "company": company,
        "cik": cik,
        "sic": sic,
        "filing_date": date_raw,
        "fiscal_year": int(year_str) if year_str.isdigit() else None,
        "mkt_cap": row.get("mkt_cap"),
        "ret": row.get("ret"),
        "dataset": DATASET_ID,
        "dataset_url": f"https://huggingface.co/datasets/{DATASET_ID}",
    }


def fetch_distinct_filings(limit: int = TARGET_COUNT) -> List[Dict]:
    """Pull rows from HF Datasets Server and pick distinct companies with rich text & metrics."""
    selected: List[Dict] = []
    seen_companies = set()

    for offset in (0, 25, 60, 100):
        if len(selected) >= limit:
            break
        resp = httpx.get(
            HF_API_URL,
            params={
                "dataset": DATASET_ID,
                "config": "default",
                "split": "train",
                "offset": offset,
                "length": 15,
            },
            timeout=30.0,
        )
        resp.raise_for_status()
        for entry in resp.json().get("rows", []):
            row = entry.get("row", {})
            company = str(row.get("company") or "").strip()
            if not company or company.lower() in seen_companies:
                continue
            if len(str(row.get("item_1") or "")) < 400 or len(str(row.get("item_1A") or "")) < 400:
                continue
            if row.get("mkt_cap") is None:
                continue
            seen_companies.add(company.lower())
            selected.append(row)
            if len(selected) >= limit:
                break
    return selected


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Fetching {TARGET_COUNT} real S&P 500 10-K filings from {DATASET_ID}...")
    rows = fetch_distinct_filings(TARGET_COUNT)
    if not rows:
        print("No suitable filings returned.")
        sys.exit(1)

    init_db()
    db = SessionLocal()
    storage = LocalFileStorage()
    pipeline = IngestionPipeline(storage=storage)
    manifest: List[Dict] = []

    try:
        for row in rows:
            company = str(row.get("company")).strip()
            date_raw = str(row.get("date") or "").split("T")[0]
            year_str = date_raw[:4] if re.match(r"^\d{4}", date_raw) else "10K"
            pdf_path = OUT_DIR / _safe_filename(company, year_str)
            meta = _write_filing_pdf(row, pdf_path)
            manifest.append(meta)

            content = pdf_path.read_bytes()
            sha = compute_sha256(content)
            # Replace any previously ingested version of the same EDGAR filename cleanly
            old_by_name = db.query(Document).filter_by(original_filename=pdf_path.name).first()
            if old_by_name and old_by_name.file_hash != sha:
                storage.delete_file(old_by_name.file_path)
                db.delete(old_by_name)
                db.commit()
            existing = db.query(Document).filter_by(file_hash=sha).first()
            if existing:
                print(f"  [SKIP] Already ingested: {pdf_path.name}")
                continue

            rel = storage.save_bytes(content, "uploads", f"{sha[:16]}_{pdf_path.name}")
            doc = Document(
                filename=pdf_path.name,
                original_filename=pdf_path.name,
                file_path=rel,
                file_hash=sha,
                file_size_bytes=len(content),
                company_name=company.title(),
                document_type="SEC-10K",
                fiscal_year=meta["fiscal_year"],
                title=f"{company.title()} — SEC Form 10-K ({date_raw})",
                status="queued",
            )
            db.add(doc)
            db.commit()
            db.refresh(doc)

            job = IngestionJob(document_id=doc.id, status="queued")
            db.add(job)
            db.commit()
            db.refresh(job)

            pipeline.run(db, doc.id, job.id)
            db.refresh(doc)
            print(f"  [INGESTED] {pdf_path.name} -> status={doc.status}, pages={doc.page_count}, warnings={len(doc.warnings or [])}")

        (OUT_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        total_docs = db.query(Document).count()
        print(f"\nDone! Added {len(manifest)} real SEC EDGAR 10-K PDFs to {OUT_DIR}")
        print(f"Total documents now in docuverify_local.db: {total_docs}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
