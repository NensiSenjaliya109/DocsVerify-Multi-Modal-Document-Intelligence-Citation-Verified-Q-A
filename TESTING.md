# Testing & Evaluation Documentation

## Automated Backend Suite (Pytest)

Run all backend tests (using the project virtual environment):
```bash
backend\.venv\Scripts\python.exe -m pytest backend\tests -v
```

Test modules:
- `backend/tests/test_documents_api.py` — Health check, PDF upload, SHA-256 duplicate detection, detail endpoint (pages, tables, checkpoints), invalid file type & fake `%PDF-` signature rejection.
- `backend/tests/test_checkpoints_and_retries.py` — Deliberate failure on page 2 confirming page 1 is preserved and checkpoint-resumed retry finishes only page 2 without re-running page 1.
- `backend/tests/test_failure_scenarios.py` — Numeric parsing, deterministic YoY/margin formulas, multi-page table continuation & uncertain-join flagging, corrupted PDF handling, embedding dimension mismatch blocking, invalid/contradictory citation rejection, prose-layout false-table filter, and Celery task helper verification.
- `backend/tests/test_retrieval_and_qa.py` — End-to-end numerical Q&A, semantic risk Q&A, out-of-domain refusal, missing-year trap refusal, unknown-company trap refusal, SSE streaming endpoint (`/api/v1/qa/ask/stream`), and monitoring overview (including `failure_rate_percent`).
- `backend/tests/test_storage_backend.py` — Pluggable `local` vs `supabase` storage backend selection and credential validation.

## 12-Case Automated Q&A Evaluation Suite

Generated from 5 realistic multi-modal corporate annual report PDFs (`sample_docs/`):
- `Apex_Technologies_10K_2024.pdf` (includes scanned Exhibit A page for OCR detection)
- `NovaSoft_Systems_10K_2024.pdf`
- `GreenGrid_Energy_10K_2024.pdf`
- `MedCore_Devices_10K_2024.pdf`
- `Helios_Logistics_10K_2024.pdf`

Run evaluation:
```bash
backend\.venv\Scripts\python.exe backend\scripts\run_evaluation.py
```

Cases covered:
1. Revenue for a specific year (numerical/hybrid)
2. R&D expenses (numerical/hybrid)
3. Year-over-year numerical comparison (comparison/SQL)
4. Comparison across multiple companies (comparison/SQL, round-robin balanced)
5. Supply chain risks (semantic/vector)
6. Cybersecurity risks (semantic/vector)
7. Operating cost factors (hybrid)
8. Operating margin (numerical/hybrid + deterministic calculation)
9. Risk summary (semantic/vector)
10. Absent / out-of-domain question (refusal)
11. Missing-year trap refusal (`2029`)
12. Unknown-company trap refusal (`QuantumHelix Corp`)

Latest report is written to [docs/evaluation_report.md](docs/evaluation_report.md) and [docs/evaluation_report.json](docs/evaluation_report.json). The script exits non-zero if any case fails.

## Frontend Build & E2E Tests

```bash
cd frontend
npx tsc --noEmit
npm run build
npx playwright install chromium   # one-time setup
npm run test:e2e
```
