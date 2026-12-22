# Architecture — DocsVerify Multi-Modal Document ETL & Citation-Verified Q&A System

## 1. High-Level System Architecture

DocsVerify separates document ingestion, storage, hybrid retrieval, citation verification, and interactive evidence viewing so each layer can fail, retry, and scale independently:

```mermaid
flowchart LR
    UI["React + TypeScript + PDF.js"] -->|REST + SSE| API["FastAPI Backend"]
    API --> PG["PostgreSQL + pgvector"]
    API --> REDIS["Redis Broker"]
    REDIS --> W1["Celery: ingestion"]
    REDIS --> W2["Celery: ocr"]
    REDIS --> W3["Celery: tables & embeddings"]
    W1 --> PIPE["IngestionPipeline (PyMuPDF / pdfplumber / OCR)"]
    PIPE --> STORE["Local / Supabase Storage"]
    PIPE --> PG
    API --> QA["QAService + CitationVerifier"]
    QA --> HYB["HybridRetriever (pgvector + ORM SQL)"]
    QA --> LLM["AI Provider (Gemini / Mock)"]
    HYB --> PG
```

---

## 2. Core Design Decisions

1. **No Arbitrary LLM SQL**
   - Numerical and table questions query `table_cells` strictly through **read-only, ORM-parameterized SQL** filtered by allowed `document_id`, `page_number`, `fiscal_year`, and metric keywords. This prevents SQL injection and schema hallucinations.
2. **Verify-Before-Stream (SSE)**
   - `POST /api/v1/qa/ask/stream` emits live progress stages (`classifying`, `retrieving`, `verifying`), verifies every claim against database provenance first, and then streams answer text chunks, calculations, and verified citations. This prevents unverified or hallucinated numbers from ever flashing in the UI.
3. **Configurable AI Provider Layer**
   - `ai_provider.py` abstracts Gemini (`google-genai`) and deterministic offline `mock` embeddings/synthesis behind a shared interface.
   - `EmbeddingProviderMismatchError` strictly blocks mixing incompatible embedding models or vector dimensions inside the same document.
4. **Streaming Upload & Pluggable Storage**
   - `storage.py` streams uploaded PDFs in 1 MB chunks, enforcing `MAX_UPLOAD_SIZE_MB` before writing permanently.
   - Supports `STORAGE_BACKEND=local` or `STORAGE_BACKEND=supabase` (mirroring objects locally on demand so PyMuPDF and pdfplumber work seamlessly).
   - Deleting a document also removes its PDF, extracted figure images, and cached scanned-page images.

---

## 3. Multi-Modal ETL & Checkpoint Recovery

Each page passes through idempotent, checkpointed stages stored in `processing_checkpoints` (`UNIQUE(document_id, page_number, stage)`):

| Stage | Scope | Technology | What It Does |
|---|---|---|---|
| `text_extraction` | Per page | PyMuPDF + OCR | Extracts layout blocks, sorts 2-column reading order, detects scanned pages (`char_count < OCR_MIN_CHAR_THRESHOLD` and images > 0), and runs OCR (`PaddleOCR` → automatic `Tesseract` fallback). |
| `table_extraction` | Per page | `pdfplumber` | Uses explicit grid lines first, then text alignment (with a heuristic filter rejecting 2-column prose). Normalizes numeric values, units, fiscal years, and cell bounding boxes into `table_rows` / `table_cells`. |
| `figure_extraction` | Per page | PyMuPDF | Extracts embedded images/charts (filtering tiny icons and full-page scans), matches captions (`Figure`, `Chart`, `Exhibit`), and saves images for API preview. |
| `normalization` | Per page | `normalizer.py` | Groups text blocks, table summaries, and figure captions into `document_chunks` with union bounding boxes. |
| `embedding` | Per page | Gemini / Mock | Embeds chunks and guards against model/dimension mismatches. |
| `multi_page_table_merge` | Per doc | `table_extractor.py` | Links consecutive-page tables with high confidence (`>= 0.72`) via `parent_table_id`; flags uncertain joins (`0.55–0.71`) with `continuation_uncertain=true` rather than silently merging. |

### Checkpoint Recovery & Retry Rules
- Every stage is **idempotent**: re-running a page replaces that page's tables, figures, and chunks cleanly before inserting fresh rows.
- Completed checkpoints are skipped unless `force=true`.
- If a page fails (e.g. simulated worker crash or transient error), previously completed pages remain intact and `POST /api/v1/documents/{id}/retry` automatically targets only failed pages/checkpoints.
- On retry completion, document warnings are rebuilt from live page/table records so resolved failures do not leave stale warnings behind.
- `workers/tasks.py` routes all Celery tasks through a shared `_execute_ingestion(...)` helper to avoid double-binding `bind=True` task calls.

---

## 4. Hybrid Retrieval Strategy & Trade-Offs

`query_classifier.py` classifies questions deterministically into `semantic`, `numerical`, `comparison`, `hybrid`, or `unanswerable`:

- **Vector Search (`document_chunks`)**
  - On **PostgreSQL + pgvector**, queries order by `DocumentChunk.embedding.cosine_distance(q_vec)` with a bounded SQL `LIMIT` (`max(top_k * 5, 40)`), leveraging the **HNSW cosine index** (`ix_document_chunks_embedding_hnsw`) for predictable query latency as documents grow.
  - On **SQLite**, falls back to in-process Python cosine similarity.
  - Combines dense similarity (`0.60`) with lexical overlap (`0.40`) to boost exact terminology recall.
- **Structured SQL Search (`table_cells`)**
  - Filters by `document_id`, `page_number`, `fiscal_year`, and metric aliases.
  - Uses deterministic `ORDER BY fiscal_year DESC NULLS LAST, page_number ASC, row_index ASC` before candidate limiting so relevant rows are never dropped arbitrarily as the database grows.
- **Cross-Company Balancing**
  - For `comparison` queries across multiple documents, `QAService._select_balanced_cells` round-robins across documents and prioritizes exact metric-label matches (`Total Revenue` over `Cost of Revenue`).
- **Trade-Off**: Hybrid retrieval adds slight latency compared with single-path search, but eliminates the most damaging failure modes: vector-only systems misread financial tables, and SQL-only systems miss narrative risks and context.

---

## 5. Citation Verification & Refusal Mechanisms

Every draft claim passes through `CitationVerifier.verify_citation(...)`:
1. **Provenance check**: Cited `document_id` and `page_number` must exist in the database.
2. **Page grounding check**: For text/figure citations, content tokens must match `document_pages.raw_text`. For structured `cell` citations, verification also checks the persisted `table_cells` row directly so valid table values extracted from dense or scanned pages are not falsely rejected.
3. **Numerical verification**: Every numeric value in a claim must match either the source evidence (within tolerance) **or** a deterministic formula result (`deterministic_yoy_change` / `deterministic_margin`) with its audit formula preserved.
4. **Refusal guardrails**:
   - Out-of-domain / personal-data trap keywords (`weather`, `world cup`, `phone number`, etc.) → refused immediately.
   - Explicit **missing fiscal year** (e.g., asking for `2029` when no evidence contains `2029`) → refused immediately.
   - **Unknown company** (company name not present in any uploaded document) → refused instead of substituting another company's metrics.
   - Zero verified claims → explicit insufficient-evidence refusal.

### PDF Coordinate Mapping
Extraction tools (PyMuPDF and pdfplumber) report top-left-origin bounding boxes `[x0, y0, x1, y1]` in PDF points. `PdfEvidenceViewer.tsx` converts them to canvas pixels using:
- `left = x0 * (viewport.width / sourcePageWidth)`
- `top  = y0 * (viewport.height / sourcePageHeight)`

---

## 6. Scalability, Rate Limits & Failure Handling

- **Horizontal Worker Scaling**: Separate Celery queues (`ingestion`, `ocr`, `tables`, `embeddings`) let CPU-heavy OCR workers scale independently from I/O-bound API and embedding workers. `worker_prefetch_multiplier=1` and `task_acks_late=True` prevent a crashed worker from losing queued tasks.
- **Free-Tier API Rate-Limit Handling**:
  - `APIRateLimiter` tracks a sliding 60-second window of requests/min (`API_MAX_RPM`) and tokens/min (`API_MAX_TPM`).
  - `GeminiAIProvider` uses exponential backoff with random jitter and detects `429` / `RESOURCE_EXHAUSTED` / quota errors explicitly for longer cooldown delays.
  - Known limitation: `APIRateLimiter` is in-process; multi-replica deployments should use a shared Redis counter for strict cluster-wide enforcement.
- **No Silent Data Loss**:
  - Scanned pages without working OCR are flagged `needs_review=true` with warnings.
  - Sparse or text-fallback tables are flagged `needs_review=true`.
  - Uncertain multi-page table merges are flagged `continuation_uncertain=true`.
  - Every API call, token count, latency, failure, and retry is persisted in `api_usage_metrics` and surfaced via `GET /api/v1/monitoring/overview` (including `failure_rate_percent`).
- **Nginx SSE Proxy**: `frontend/nginx.conf` sets `proxy_buffering off; proxy_cache off; proxy_read_timeout 300s;` so Server-Sent Events stream cleanly to the browser.
