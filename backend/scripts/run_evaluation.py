"""Automated Q&A evaluation suite covering all 10 required assignment scenarios."""

import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.database import SessionLocal, init_db
from app.models import Document, IngestionJob
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.qa_service import QAService
from app.storage import LocalFileStorage, compute_sha256

SAMPLE_DIR = BACKEND_DIR.parent / "sample_docs"

EVAL_CASES = [
    {"id": 1, "name": "Revenue for a specific year", "question": "What was Apex Technologies total revenue for 2024?", "expect_insufficient": False, "expect_contains": ["15,500"]},
    {"id": 2, "name": "R&D expenses", "question": "What were Apex Technologies research and development expenses in 2024?", "expect_insufficient": False, "expect_contains": ["2,635"]},
    {"id": 3, "name": "Year-over-year numerical comparison", "question": "Compare year-over-year revenue growth for Apex Technologies from 2023 to 2024", "expect_insufficient": False, "expect_contains": ["25"]},
    {"id": 4, "name": "Comparison across multiple companies", "question": "Compare revenue for 2024 across Apex Technologies and NovaSoft Systems", "expect_insufficient": False, "expect_contains": ["15,500", "9,360"]},
    {"id": 5, "name": "Supply chain risks", "question": "What are the main supply chain risks for Apex Technologies?", "expect_insufficient": False, "expect_contains": ["semiconductor"]},
    {"id": 6, "name": "Cybersecurity risks", "question": "Summarize cybersecurity risks for NovaSoft Systems", "expect_insufficient": False, "expect_contains": ["ransomware", "tenant", "cybersecurity"]},
    {"id": 7, "name": "Operating cost factors", "question": "What are the operating cost factors for GreenGrid Energy?", "expect_insufficient": False, "expect_contains": ["silicon", "copper", "cost"]},
    {"id": 8, "name": "Operating margin", "question": "What is the operating margin for Apex Technologies in 2024?", "expect_insufficient": False, "expect_contains": ["24"]},
    {"id": 9, "name": "Risk summary", "question": "Provide a risk summary for MedCore Devices", "expect_insufficient": False, "expect_contains": ["supply chain", "cybersecurity"]},
    {"id": 10, "name": "Absent / out-of-domain question", "question": "What was the weather in Tokyo yesterday and who won the World Cup?", "expect_insufficient": True, "expect_contains": []},
    {"id": 11, "name": "Missing-year trap refusal", "question": "What was Apex Technologies total revenue in 2029?", "expect_insufficient": True, "expect_contains": []},
    {"id": 12, "name": "Unknown-company trap refusal", "question": "What was QuantumHelix Corp total revenue in 2024?", "expect_insufficient": True, "expect_contains": []},
]


def run_evaluation():
    init_db()
    db = SessionLocal()
    storage = LocalFileStorage()
    pipeline = IngestionPipeline(storage=storage)
    qa = QAService()

    # Ingest sample docs idempotently
    for pdf_path in sorted(SAMPLE_DIR.glob("*.pdf")):
        content = pdf_path.read_bytes()
        sha = compute_sha256(content)
        existing = db.query(Document).filter_by(file_hash=sha).first()
        if existing:
            continue
        rel = storage.save_bytes(content, "uploads", f"{sha[:16]}_{pdf_path.name}")
        company = pdf_path.name.split("_10K_")[0].replace("_", " ")
        doc = Document(
            filename=pdf_path.name,
            original_filename=pdf_path.name,
            file_path=rel,
            file_hash=sha,
            file_size_bytes=len(content),
            company_name=company,
            document_type="10-K",
            fiscal_year=2024,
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

    results = []
    passed = 0
    for case in EVAL_CASES:
        rec = qa.ask(db, case["question"])
        ans_low = rec.answer.lower()
        if case["expect_insufficient"]:
            ok = rec.insufficient_evidence is True
            detail = "Correctly refused insufficient/out-of-domain question" if ok else "Failed to refuse!"
        else:
            has_content = any(term.lower() in ans_low for term in case["expect_contains"])
            has_citations = (rec.verification_summary or {}).get("verified_claims", 0) > 0
            ok = (not rec.insufficient_evidence) and has_content and has_citations
            detail = f"verified_claims={(rec.verification_summary or {}).get('verified_claims', 0)}, content_match={has_content}"
        if ok:
            passed += 1
        results.append({
            "id": case["id"],
            "name": case["name"],
            "question": case["question"],
            "question_type": rec.question_type,
            "retrieval_strategy": rec.retrieval_strategy,
            "insufficient_evidence": rec.insufficient_evidence,
            "verification_passed": rec.verification_passed,
            "latency_ms": rec.latency_ms,
            "passed": ok,
            "detail": detail,
            "answer_preview": rec.answer[:240],
        })

    docs_dir = BACKEND_DIR.parent / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "total": len(EVAL_CASES),
        "passed": passed,
        "failed": len(EVAL_CASES) - passed,
        "pass_rate": round((passed / len(EVAL_CASES)) * 100, 1),
        "results": results,
    }
    (docs_dir / "evaluation_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    md_lines = [
        "# Automated Q&A Evaluation Report",
        "",
        f"**Score:** {passed}/{len(EVAL_CASES)} passed ({report['pass_rate']}%)",
        "",
        "| # | Test Case | Type | Strategy | Latency | Result | Detail |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        status = "PASS" if r["passed"] else "FAIL"
        md_lines.append(f"| {r['id']} | {r['name']} | {r['question_type']} | {r['retrieval_strategy']} | {r['latency_ms']}ms | **{status}** | {r['detail']} |")
    (docs_dir / "evaluation_report.md").write_text("\n".join(md_lines), encoding="utf-8")
    print(f"Evaluation complete: {passed}/{len(EVAL_CASES)} passed ({report['pass_rate']}%)")
    db.close()
    if passed < len(EVAL_CASES):
        sys.exit(1)


if __name__ == "__main__":
    run_evaluation()
