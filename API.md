# API Documentation

Base URL: `http://localhost:8000/api/v1` (except `/health`)  
Interactive Swagger UI: `http://localhost:8000/docs`

**Authentication (optional):** If `API_KEYS` is configured in `.env`, send `X-API-Key: <key>` on all `/api/v1/*` requests. When empty (default local dev), endpoints are open.

**HTTP Rate Limiting:** Controlled by `RATE_LIMIT_PER_MINUTE_HTTP` (default `120` requests/minute per client IP). Exceeding it returns `429 Too Many Requests`.

---

## Health

### `GET /health`
Returns service health, active database dialect, configured AI/OCR providers, and embedding dimension.

**Response `200 OK`:**
```json
{
  "status": "ok",
  "app": "DocuVerify Multi-Modal ETL & Q&A",
  "database_dialect": "sqlite",
  "llm_provider": "mock",
  "embedding_provider": "mock",
  "embedding_dimension": 768,
  "ocr_provider": "paddleocr"
}
```

---

## Documents

### `POST /api/v1/documents/upload`
Upload a PDF (`multipart/form-data`). Streams the file to storage, validates extension, size (`MAX_UPLOAD_SIZE_MB`), and `%PDF-` signature, and deduplicates via SHA-256 hash.

**Form Fields:**
- `file` *(required)* — PDF file
- `company_name` *(optional)* — e.g. `"Apex Technologies"`
- `document_type` *(optional, default `"annual_report"`)* — e.g. `"10-K"`
- `fiscal_year` *(optional, int)* — e.g. `2024`
- `title` *(optional)* — Display title

**Response `201 Created`:**
```json
{
  "document_id": "b5f7c722-bd7e-4d94-897c-65219870ac3e",
  "job_id": "9f21a3e0-...",
  "filename": "Apex_Technologies_10K_2024.pdf",
  "status": "completed_with_warnings",
  "duplicate": false,
  "message": "Document uploaded and ingestion started."
}
```
If the same SHA-256 hash was already uploaded, `duplicate` is `true` and `job_id` is `null`.

**Errors:** `400` (unsupported extension, empty file, missing `%PDF-` header), `413` (exceeds max size), `502` (Supabase upload failure).

### `GET /api/v1/documents`
List uploaded documents with status, progress, page/table/figure counts, warning counts, failed page count, and failed checkpoint count.

**Query Params (optional):**
- `status` — Filter by status (`queued`, `processing`, `completed`, `completed_with_warnings`, `failed`)
- `company` — Case-insensitive substring match on `company_name`

### `GET /api/v1/documents/{document_id}`
Full document detail including `pages`, `tables`, `figures`, `checkpoints`, `latest_job`, `warnings`, `failed_checkpoint_count`, and inferred `entities` (`companies`, `fiscal_years`, `metrics`).

**Errors:** `404` if document not found.

### `GET /api/v1/documents/{document_id}/file`
Streams the original PDF with `Content-Type: application/pdf` and `Accept-Ranges: bytes` for PDF.js.

**Errors:** `404` if document or stored PDF file is missing.

### `GET /api/v1/documents/{document_id}/figures/{figure_id}/image`
Serves an extracted figure or chart image (`image/png`, `image/jpeg`, `image/webp`, or `application/octet-stream`).

**Errors:** `404` if figure record or image file is missing.

### `POST /api/v1/documents/{document_id}/retry`
Resume ingestion from failed checkpoints without re-running completed pages or stages. If `pages` is omitted and `force` is `false`, automatically retries all pages with `failed` checkpoints.

**Request Body:**
```json
{
  "pages": [2, 3],
  "stages": ["table_extraction"],
  "force": false
}
```

**Response `200 OK`:** Same schema as `POST /api/v1/documents/upload`.

### `GET /api/v1/documents/{document_id}/logs`
Returns up to 100 most recent processing logs for the document.

### `DELETE /api/v1/documents/{document_id}`
Deletes the document record, cascaded child rows (pages, chunks, tables, rows, cells, figures, jobs, checkpoints, logs), and stored PDF, figure, and cached page-image files.

**Response `200 OK`:**
```json
{
  "deleted": true,
  "document_id": "b5f7c722-bd7e-4d94-897c-65219870ac3e"
}
```

---

## Question Answering

### `POST /api/v1/qa/ask`
Run citation-verified Q&A synchronously and persist the query and citations.

**Request Body:**
```json
{
  "question": "What was Apex Technologies total revenue for 2024?",
  "document_ids": ["b5f7c722-bd7e-4d94-897c-65219870ac3e"],
  "page_numbers": [1, 2],
  "top_k": 8
}
```
Validation: `question` length 3–2000; `top_k` between 1 and 20. `document_ids` and `page_numbers` are optional.

**Response `200 OK`:**
```json
{
  "query_id": "e1d2c3b4-...",
  "question": "What was Apex Technologies total revenue for 2024?",
  "question_type": "numerical",
  "retrieval_strategy": "hybrid",
  "answer": "Apex Technologies (2024) reported Total Revenue of $15,500 (FY 2024). [Apex_Technologies_10K_2024.pdf, p.2]",
  "insufficient_evidence": false,
  "verification_passed": true,
  "verification_summary": {
    "total_claims": 1,
    "verified_claims": 1,
    "rejected_claims": 0,
    "citations_count": 1
  },
  "claims": [
    {
      "claim": "Apex Technologies (2024) reported Total Revenue of $15,500 (FY 2024).",
      "verified": true,
      "citation_ids": ["cit-uuid"],
      "calculation_method": null,
      "rejection_reason": null
    }
  ],
  "calculations": [],
  "citations": [
    {
      "id": "cit-uuid",
      "document_id": "b5f7c722-bd7e-4d94-897c-65219870ac3e",
      "document_name": "Apex_Technologies_10K_2024.pdf",
      "page_number": 2,
      "source_type": "cell",
      "bbox": [370.0, 136.0, 468.0, 164.0],
      "page_width": 612.0,
      "page_height": 792.0,
      "evidence_text": "Total Revenue | FY 2024: $15,500",
      "associated_claim": "Apex Technologies (2024) reported Total Revenue of $15,500 (FY 2024).",
      "verified": true,
      "verification_status": "verified",
      "verification_reason": "Claim numbers and document/page provenance verified against source evidence.",
      "calculation_method": null,
      "confidence_score": 0.94
    }
  ],
  "latency_ms": 42,
  "prompt_tokens": 18,
  "completion_tokens": 12,
  "total_tokens": 30,
  "llm_provider": "mock",
  "llm_model": "local-deterministic-v1"
}
```

### `POST /api/v1/qa/ask/stream`
Same request body as `POST /api/v1/qa/ask`. Streams **Server-Sent Events (`text/event-stream`)** with headers `Cache-Control: no-cache`, `Connection: keep-alive`, and `X-Accel-Buffering: no`.

**Emitted Events (in order):**
1. `event: status` — `{ "stage": "classifying" | "retrieving" | "verifying", "message": "..." }`
2. `event: classification` — `{ "question_type": "...", "retrieval_strategy": "...", "years": [...], "metrics": [...] }`
3. `event: calculation` *(0 or more)* — Deterministic formula audit object (`yoy_change` or `operating_margin`)
4. `event: token` *(1 or more)* — `{ "text": "..." }` verified answer text chunk
5. `event: citation` *(0 or more)* — Full citation object with bounding box
6. `event: done` — Complete `AskResponse` payload plus `stream_elapsed_ms`

### `GET /api/v1/qa/history`
List recent persisted Q&A queries and citations (`limit`, default `20`, max `100`).

### `GET /api/v1/qa/{query_id}`
Fetch a single persisted query and its citations. Returns `404` if not found.

---

## Jobs & Checkpoints

### `GET /api/v1/jobs`
List ingestion jobs (`limit`, default `50`, max `200`).

### `GET /api/v1/jobs/{job_id}`
Get a single ingestion job's status and summary JSON. Returns `404` if not found.

### `GET /api/v1/jobs/{job_id}/checkpoints`
List page-level and stage-level checkpoints for a job.

---

## Monitoring

### `GET /api/v1/monitoring/overview`
Returns aggregated live system metrics:
- Document counts (`total_documents`, `completed_documents`, `failed_documents`, `processing_documents`)
- Extraction totals (`total_pages_processed`, `total_tables_extracted`, `total_figures_extracted`, `total_chunks`, `extraction_warnings_count`, `failed_checkpoints_count`)
- Performance (`avg_processing_duration_ms`, `avg_query_latency_ms`, `total_queries`)
- API usage & reliability (`total_api_calls`, `total_tokens_used`, `total_api_failures`, `failure_rate_percent`, `total_retries`)
- Live rate limits (`current_rpm`, `current_tpm`, `rpm_limit`, `tpm_limit`)
- `documents_status`, `recent_logs` (last 30), and `recent_queries` (last 15)

---

## Standard Error Format

FastAPI returns JSON error bodies:
```json
{ "detail": "Document not found." }
```

| HTTP Status | Meaning |
|---|---|
| `400 Bad Request` | Invalid file type, empty PDF, missing `%PDF-` signature, or unsafe path |
| `401 Unauthorized` | Missing or invalid `X-API-Key` (when `API_KEYS` is set) |
| `404 Not Found` | Document, PDF file, figure image, query, or job not found |
| `413 Payload Too Large` | Uploaded PDF exceeds `MAX_UPLOAD_SIZE_MB` |
| `422 Unprocessable Entity` | Request validation failed (e.g., question too short) |
| `429 Too Many Requests` | HTTP rate limit exceeded |
| `502 Bad Gateway` | External storage (Supabase) upload error |
