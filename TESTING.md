# Testing & Evaluation Documentation

## Automated Pytest Suite

Run all tests:
```bash
pytest backend/tests -v
```

Test modules:
- `backend/tests/test_documents_api.py` — Health check, PDF upload, SHA-256 duplicate detection, detail endpoint (pages, tables, checkpoints), invalid file type & fake `%PDF-` signature rejection.
- `backend/tests/test_checkpoints_and_retries.py` — Deliberate failure on page 2 confirming page 1 is preserved and checkpoint-resumed retry finishes only page 2 without re-running page 1.
- `backend/tests/test_failure_scenarios.py` — Numeric parsing, deterministic YoY/margin formulas, multi-page table continuation & uncertain-join flagging, corrupted PDF handling, embedding dimension mismatch blocking, and invalid/contradictory citation rejection.
- `backend/tests/test_retrieval_and_qa.py` — End-to-end numerical Q&A, semantic risk Q&A, unanswerable/out-of-domain refusal, and live monitoring overview verification.

## 10-Case Automated Evaluation Suite

Generated from 5 realistic multi-modal corporate annual report PDFs (`sample_docs/`):
- `Apex_Technologies_10K_2024.pdf` (includes scanned Exhibit A page for OCR detection)
- `NovaSoft_Systems_10K_2024.pdf`
- `GreenGrid_Energy_10K_2024.pdf`
- `MedCore_Devices_10K_2024.pdf`
- `Helios_Logistics_10K_2024.pdf`

Run evaluation:
```bash
python backend/scripts/run_evaluation.py
```

Latest report is written to [docs/evaluation_report.md](docs/evaluation_report.md) and [docs/evaluation_report.json](docs/evaluation_report.json).
