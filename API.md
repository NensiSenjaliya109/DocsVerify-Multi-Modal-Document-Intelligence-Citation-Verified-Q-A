# API Documentation

Base URL: `http://localhost:8000/api/v1`  
Interactive Swagger UI: `http://localhost:8000/docs`

Optional authentication: If `API_KEYS` is configured in `.env`, send `X-API-Key: <key>` on all `/api/v1/*` endpoints.

## Health

- `GET /health` — Service health, database dialect, configured LLM/embedding/OCR providers, and embedding dimension.

## Documents

- `POST /api/v1/documents/upload` (`multipart/form-data`)
  - Fields: `file` (PDF), `company_name` (opt), `document_type` (opt), `fiscal_year` (opt), `title` (opt)
  - Validates extension, size limit, and `%PDF-` header. Deduplicates via SHA-256 hash.
- `GET /api/v1/documents` — List uploaded documents with status, page count, extracted table/figure counts, warning counts, and token totals.
- `GET /api/v1/documents/{document_id}` — Full document detail including `pages`, `tables`, `figures`, `checkpoints`, `latest_job`, and inferred `entities`.
- `GET /api/v1/documents/{document_id}/file` — Streams original PDF with `Accept-Ranges: bytes` for PDF.js.
- `POST /api/v1/documents/{document_id}/retry`
  - Body: `{ "pages": [2, 3], "stages": ["table_extraction"], "force": false }`
  - Resumes from failed checkpoints without re-running completed pages/stages.
- `GET /api/v1/documents/{document_id}/logs` — Processing logs for the document.
- `DELETE /api/v1/documents/{document_id}` — Deletes the document record, cascaded rows, and stored PDF file.

## Question Answering

- `POST /api/v1/qa/ask`
  - Body: `{ "question": "...", "document_ids": ["..."], "page_numbers": [1, 2], "top_k": 8 }`
  - Returns `question_type`, `retrieval_strategy`, `answer`, `insufficient_evidence`, `verification_passed`, `claims`, `calculations`, `citations` (with bounding boxes), `latency_ms`, and token usage.
- `GET /api/v1/qa/history` — Recent queries and verified citations.
- `GET /api/v1/qa/{query_id}` — Retrieve a single persisted query and its citations.

## Jobs & Checkpoints

- `GET /api/v1/jobs` — List ingestion jobs.
- `GET /api/v1/jobs/{job_id}` — Job status & summary metrics.
- `GET /api/v1/jobs/{job_id}/checkpoints` — Page-level and stage-level checkpoints for a job.

## Monitoring

- `GET /api/v1/monitoring/overview` — Aggregated counts, average processing duration, average query latency, total API calls/tokens/failures/retries, live RPM/TPM usage, extraction warnings, recent logs, and recent queries.
