# Multi-Modal Document Intelligence & Citation-Verified Q&A System

> A full-stack web application that reads complex, multi-page PDF documents (including multi-column layouts, tables, charts/figures, and scanned pages), stores structured and searchable data, and answers questions with **verified, clickable citations** that jump straight to the exact page and highlight the supporting evidence.

## Live Demo

- **Frontend (Cloudflare Workers):** https://docsverify-multi-modal-document-intelligence-citation-veri.nensisenjaliya66.workers.dev
- **Backend API (Render):** https://docuverify-backend-hljz.onrender.com/api/v1
- **Backend Health Check:** https://docuverify-backend-hljz.onrender.com/health
- **Database & Storage:** Supabase (PostgreSQL with `pgvector` + private Storage bucket `documents`)

---

## 1. Project Overview & Problem Statement

Organizations often store critical facts inside long PDF reports (annual reports, 10-K filings, research papers, invoices). Standard text-only chatbots and simple RAG scripts frequently:
- Break on **multi-column layouts**, reading lines in the wrong order.
- Flatten **financial tables**, losing row/column relationships and misquoting numbers.
- Silently skip **scanned pages** or **embedded charts**.
- **Hallucinate numbers** or mix up companies/years when evidence is missing.
- Provide no way to visually **verify where an answer came from**.

**DocsVerify** solves this with a multi-modal ETL (Extract, Transform, Load) pipeline, checkpoint-based background workers, hybrid vector + structured SQL retrieval, deterministic financial math, strict claim-level citation verification, and an interactive split-screen PDF.js viewer.

---

## 2. Main Features

- **Multi-Modal PDF Ingestion (ETL)**
  - Handles multi-page PDF uploads with streaming size validation (up to `MAX_UPLOAD_SIZE_MB`), `%PDF-` signature checks, and SHA-256 duplicate prevention.
  - **PyMuPDF** extracts native text, detects two-column reading order, and extracts embedded charts/figures with captions.
  - **pdfplumber** extracts bordered and borderless tables with per-cell bounding boxes (with a heuristic filter that rejects two-column prose mistakenly detected as tables).
  - **OCR** detects scanned pages automatically. Uses **PaddleOCR** by default with **automatic fallback to Tesseract**, and flags failed or low-confidence pages for human review (never silently drops data).
  - **Multi-Page Table Continuation** detects tables split across consecutive pages and links them via `parent_table_id` (or flags uncertain joins for manual review).
- **Checkpoint-Based Recovery & Async Workers**
  - Uses **Celery + Redis** with dedicated queues (`ingestion`, `ocr`, `tables`, `embeddings`).
  - Tracks page-level and stage-level checkpoints (`text_extraction`, `table_extraction`, `figure_extraction`, `normalization`, `embedding`, `multi_page_table_merge`).
  - If a page or stage fails, already-completed pages stay preserved and retries resume only from failed work.
- **Hybrid Storage & Retrieval**
  - **PostgreSQL + pgvector** stores relational tables, cells, chunks, checkpoints, citations, logs, and vector embeddings (with HNSW cosine index).
  - Local **SQLite** zero-setup fallback works out of the box for development and tests.
  - Deterministic query classifier routes questions to **vector search**, **safe parameterized SQL**, or **hybrid retrieval**.
- **Citation-Verified Q&A & Refusal Safety**
  - Every factual claim is checked against the database (document ID, page number, text overlap, and exact numbers or deterministic calculation formula).
  - Supports **deterministic calculations** (year-over-year change and operating margin) with auditable formulas.
  - **Refuses explicitly** on out-of-domain questions, missing years (e.g., asking for 2029 revenue), unknown companies, or insufficient evidence.
  - **Hybrid Vector + SQL Search**: `pgvector` HNSW cosine similarity (with native `comparator_factory` on `EmbeddingVector` and safe Python fallback) plus parameterized SQL over `table_cells`.
  - **Real-time SSE streaming** (`/api/v1/qa/ask/stream`) streams progress status, verified answer chunks, calculations, clickable citations, and real `event: error` messages — with automatic non-streaming fallback if a stream drops.
  - **Graceful Fallbacks**: Lexical fallback on query-time embedding errors and representative executive-summary chunk fallback for broad document summary prompts (e.g., *"Summarize the key details of this document"*).
- **Interactive Frontend (React + TypeScript + PDF.js)**
  - **Document Library** with batched O(1) summary count queries (eliminating N+1 round-trips), cold-start loading indicator, visible **Connection Error** banner with retry, status badges, page/table/figure counts, failure banners, and one-click retry controls.
  - **Document Inspector Modal** with tabs for **Pages**, **Tables**, **Figures** (image previews), **Entities** (companies, fiscal years, metrics), **Checkpoints**, and **Warnings**.
  - **Split-Screen Citation Q&A Workspace** with streaming answers, transparent rejected-claim counts, and clickable citations that jump to the exact page and draw a bounding-box highlight over the evidence.
  - **Monitoring Dashboard** showing processing duration, query latency, API calls/tokens, API failure rate %, retries, live RPM/TPM usage, recent queries, and processing logs.

---

## 3. Technologies & Tools Used

| Layer | Technology |
|---|---|
| Frontend | React 18, TypeScript, Vite, Tailwind CSS, Lucide Icons |
| PDF Viewer | PDF.js (`pdfjs-dist`) |
| Backend API | Python 3.11+, FastAPI, Pydantic v2, Uvicorn |
| PDF / Text / Figures | PyMuPDF (`fitz`), Pillow |
| Table Extraction | pdfplumber |
| OCR | PaddleOCR (default), Tesseract fallback (`pytesseract`) |
| Database & Vectors | PostgreSQL 16 + `pgvector` (SQLite fallback for local dev/tests) |
| Migrations & ORM | SQLAlchemy 2.0 + Alembic |
| Background Workers | Celery 5 + Redis 7 |
| AI Provider | Google Gemini (`google-genai`) + deterministic offline `mock` provider |
| File Storage | Local disk or Supabase Storage (`STORAGE_BACKEND`) |
| Deployment | Docker Compose, Render (`render.yaml`), Cloudflare Workers (`wrangler.jsonc`) |
| Testing | Pytest (backend), Playwright (frontend E2E), 12-case automated Q&A evaluation |

---

## 4. Architecture & Folder Structure

```mermaid
flowchart LR
    UI["React + TypeScript + PDF.js"] -->|REST + SSE| API["FastAPI Backend"]
    API --> PG["PostgreSQL + pgvector (or SQLite)"]
    API --> REDIS["Redis Broker"]
    REDIS --> W1["Celery: ingestion"]
    REDIS --> W2["Celery: ocr"]
    REDIS --> W3["Celery: tables & embeddings"]
    W1 --> PIPE["IngestionPipeline"]
    PIPE --> STORE["Local / Supabase Storage"]
    PIPE --> PG
    API --> QA["QAService + CitationVerifier"]
    QA --> HYB["HybridRetriever (pgvector + ORM SQL)"]
    QA --> LLM["AI Provider (Gemini / Mock)"]
    HYB --> PG
```

```text
DocsVerify-Multi-Modal-Document-Intelligence-Citation-Verified-Q-A/
├── backend/
│   ├── alembic/                  # Database migrations (0001_initial_schema.py)
│   ├── app/
│   │   ├── api/                  # FastAPI routers: documents, qa, jobs, monitoring
│   │   ├── services/             # ETL, OCR, tables, figures, normalizer, retrieval, QA, verifier, rate limiter
│   │   ├── workers/              # Celery tasks (ingestion, retry, ocr, tables, embeddings)
│   │   ├── celery_app.py         # Celery queues and broker config
│   │   ├── config.py             # Environment settings (Pydantic)
│   │   ├── database.py           # SQLAlchemy engine & session setup
│   │   ├── models.py             # 14 relational + pgvector ORM models
│   │   ├── schemas.py            # API request/response models
│   │   ├── security.py           # Optional API key auth & HTTP rate limiting
│   │   └── storage.py            # Streaming Local & Supabase storage backends
│   ├── scripts/
│   │   ├── generate_sample_pdfs.py  # Generates 5 realistic multi-modal 10-K sample PDFs
│   │   └── run_evaluation.py        # 12-case automated Q&A evaluation script
│   ├── tests/                    # Pytest suite (API, checkpoints, failures, Q&A, storage)
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── api/client.ts         # REST + SSE streaming API client
│   │   ├── components/           # Navbar, DocumentLibrary, DocumentDetailModal, QAWorkspace, PdfEvidenceViewer, MonitoringDashboard, StatusBadge
│   │   ├── types/index.ts        # Shared TypeScript interfaces
│   │   └── App.tsx
│   ├── tests/e2e.spec.ts         # Playwright E2E tests
│   ├── nginx.conf                # Nginx reverse proxy (SSE buffering disabled)
│   └── Dockerfile
├── sample_docs/                  # Generated multi-modal 10-K PDFs
├── docs/                         # evaluation_report.md & evaluation_report.json
├── docker-compose.yml            # Full stack: Postgres+pgvector, Redis, API, 3 workers, Frontend
├── render.yaml                   # Render blueprint for backend + workers
├── .env.example                  # Environment variables template
├── ARCHITECTURE.md               # Deep technical architecture & trade-offs
├── API.md                        # Complete REST & SSE API reference
└── TESTING.md                    # Test suite & evaluation guide
```

---

## 5. Complete End-to-End Workflow

1. **Upload**: User uploads a PDF from the Document Library (or `POST /api/v1/documents/upload`). The file is streamed to disk, checked for size and `%PDF-` signature, and hashed with SHA-256 to prevent duplicates.
2. **Job Queueing**: A `documents` row and an `ingestion_jobs` row are created. In Docker/production, Celery dispatches the job to Redis (`CELERY_TASK_ALWAYS_EAGER=false`). In local no-Redis mode, it runs eagerly in-process.
3. **Multi-Modal ETL (Per Page)**:
   - **`text_extraction`**: PyMuPDF reads text blocks and sorts two-column layouts left-to-right. If a page has very little native text plus an embedded image, it is flagged as scanned and sent to OCR (PaddleOCR → Tesseract fallback).
   - **`table_extraction`**: `pdfplumber` extracts tables using grid lines first, then text alignment (skipping two-column prose). Every cell's numeric value, currency/unit, fiscal year, and bounding box is stored in `table_cells`.
   - **`figure_extraction`**: PyMuPDF extracts embedded images/charts (ignoring tiny icons), matches nearby captions (`Figure 1`, `Chart 2`), and saves images to storage.
   - **`normalization`**: Combines text blocks, table summaries, and figure captions into `document_chunks` with union bounding boxes.
   - **`embedding`**: Generates **768-dim** normalized vectors via Gemini (`gemini-embedding-2`, wrapped as `types.Content` with `output_dimensionality=768` and strict vector count check) or deterministic offline `mock` embeddings. Strictly blocks mixing incompatible embedding dimensions during ingestion.
4. **Multi-Page Table Merge (Per Document)**: Consecutive-page tables with matching columns/headers are linked via `parent_table_id`; ambiguous matches are flagged `continuation_uncertain=true` for review.
5. **Question Answering & Streaming Verification**:
   - User asks a question in the Citation Q&A workspace.
   - Query classifier labels it `semantic`, `numerical`, `comparison`, `hybrid`, or `unanswerable`.
   - Hybrid retriever runs `pgvector` cosine distance search (on PostgreSQL) + safe ORM-parameterized SQL over `table_cells`.
   - Guardrails refuse out-of-domain, missing-year, and unknown-company questions immediately.
   - `QAService` computes deterministic YoY / operating margin math, optionally refines wording with Gemini, and passes **every claim** through `CitationVerifier`.
   - SSE (`/api/v1/qa/ask/stream`) streams status updates, the verified answer, calculations, and clickable citations.
6. **Visual Evidence Highlight**: Clicking any citation loads the PDF in PDF.js, navigates to the cited page, and overlays a highlighted box using converted PDF-to-canvas coordinates.

---

## 6. How Key Subsystems Work (Simple Explanation)

- **ETL & Checkpoints**: Every page × stage pair has its own row in `processing_checkpoints`. If page 4 fails during table extraction, pages 1–3 stay `completed`. Clicking **Retry** runs only page 4 (or the failed stage), preserving completed work and clearing stale warnings once fixed.
- **OCR**: If a page has fewer than `OCR_MIN_CHAR_THRESHOLD` (default `40`) characters of selectable text and contains an image, it is rendered at `OCR_RENDER_DPI` (default `200`) and sent to PaddleOCR. If PaddleOCR fails or isn't installed, it automatically tries Tesseract. If both fail, the page is marked `warning` / `needs_review=true` with explicit warnings—never hidden.
- **Table Extraction**: Uses `pdfplumber` bordered-line detection first because grid lines are accurate. Only if no grid tables exist does it fall back to text alignment, and it runs a prose-layout heuristic to avoid turning two-column paragraphs into fake tables.
- **Hybrid Retrieval**:
  - Narrative questions (risks, summaries, strategy) → **vector search** over `document_chunks` (dense cosine + lexical overlap boost).
  - Numerical/table questions (revenue, R&D, comparisons) → **parameterized SQL** over `table_cells` with exact numeric parsing and deterministic ordering.
  - Combined questions → **hybrid** (both SQL cells and narrative chunks).
  - Arbitrary LLM-generated SQL is **never** executed.
- **Citation Verification & Refusal**: Before returning any claim, the verifier confirms: (1) the document and page exist in the DB, (2) evidence text matches that page (or the exact `table_cells` row for table citations), and (3) every number in the claim matches either the source text or a deterministic calculation formula. Unsupported claims are rejected and counted in `verification_summary.rejected_claims`. If zero claims verify—or the question asks for an unknown company/missing year/out-of-domain topic—the system refuses explicitly.

---

## 7. Database Design & Background Workers

The schema (`backend/app/models.py`, Alembic migration `0001_initial_schema.py`) includes **14 tables**:

- **Document & Layout**: `documents`, `document_pages`, `document_chunks` (with `pgvector` HNSW cosine index on PostgreSQL)
- **Tables & Figures**: `extracted_tables`, `table_rows`, `table_cells`, `extracted_figures`
- **Jobs & Observability**: `ingestion_jobs`, `processing_checkpoints`, `processing_logs`, `api_usage_metrics`
- **Q&A & Citations**: `queries`, `citations`, `query_citations`

**Celery Queues** (`backend/app/celery_app.py`):
- `ingestion` — Full document pipeline & retry orchestration
- `ocr` — Dedicated queue for heavy OCR pages
- `tables` — Structured table extraction
- `embeddings` — Vector embedding generation

Because each queue is independent, you can scale OCR workers separately from ingestion or embedding workers simply by adding more containers or increasing concurrency.

---

## 8. Installation & Environment Setup

### Prerequisites
- **Option A (Recommended)**: Docker & Docker Compose
- **Option B (Local Dev)**: Python 3.11+ (tested on 3.13), Node.js 20+, npm

### Environment Variables (`.env`)

Copy `.env.example` to `.env`:
```bash
cp .env.example .env
```

Key settings (never commit your real `.env` or API keys to Git!):

| Variable | Default / Example | Purpose |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./docuverify_local.db` (dev) / `postgresql+psycopg2://...` (prod) | Database connection string |
| `REDIS_URL` / `CELERY_BROKER_URL` | `redis://localhost:6379/0` | Redis queue URL |
| `CELERY_TASK_ALWAYS_EAGER` | `true` (local without Redis) / `false` (Docker/prod) | Run jobs inline vs via Celery workers |
| `STORAGE_BACKEND` | `local` or `supabase` | Where PDFs & extracted figures are stored |
| `STORAGE_DIR` | `./storage` | Local directory for uploads/figures/pages |
| `MAX_UPLOAD_SIZE_MB` | `50` | Maximum allowed PDF upload size |
| `OCR_PROVIDER` | `paddleocr` / `tesseract` / `none` | OCR engine (PaddleOCR falls back to Tesseract) |
| `LLM_PROVIDER` | `gemini` or `mock` | Answer synthesis wording (`mock` returns instant direct extracted quotes/calculations with real vector search) |
| `EMBEDDING_PROVIDER` | `gemini` or `mock` | Vector embedding provider |
| `GEMINI_API_KEY` | *(secret)* | Required only when using `gemini` |
| `GEMINI_LLM_MODEL` | `gemini-3.6-flash` | Gemini text generation model (replaces shut-down `gemini-2.0-flash`) |
| `GEMINI_EMBEDDING_MODEL` | `gemini-embedding-2` | Gemini embedding model (replaces shut-down `text-embedding-004`) |
| `EMBEDDING_DIMENSION` | `768` | Vector size requested via `output_dimensionality=768` (do not change without re-indexing) |
| `API_MAX_RPM` / `API_MAX_TPM` | `15` / `100000` | Free-tier sliding-window rate limits |
| `API_KEYS` | *(empty = open dev)* | Optional comma-separated `X-API-Key` values |
| `VITE_API_BASE_URL` | `http://localhost:8000/api/v1` | Frontend API base URL (for cloud hosting) |

---

## 9. How to Run the Application

### Option A: Docker Compose (Recommended — Full Stack)
```bash
cp .env.example .env
# Edit .env: add GEMINI_API_KEY, OR set LLM_PROVIDER=mock and EMBEDDING_PROVIDER=mock
docker compose up --build
```
- **Frontend UI**: `http://localhost:3000`
- **Backend API & Swagger Docs**: `http://localhost:8000/docs`
- **PostgreSQL + pgvector**: `localhost:5432`
- **Redis**: `localhost:6379`
- **Celery Workers**: `worker_default`, `worker_ocr`, `worker_tables`

### Option B: Local Development (Without Docker)

**1. Backend (runs with SQLite + eager tasks by default if no `.env` Postgres/Redis is set)**
```powershell
# Windows PowerShell (from project root)
python -m venv backend\.venv
backend\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
cd backend
uvicorn app.main:app --reload --port 8000
```
*(Linux/macOS: `source backend/.venv/bin/activate`)*

**2. Optional Celery Workers (only if running PostgreSQL + Redis locally with `CELERY_TASK_ALWAYS_EAGER=false`)**
```bash
cd backend
celery -A app.celery_app.celery_app worker -Q ingestion,default --concurrency=2 --loglevel=info
celery -A app.celery_app.celery_app worker -Q ocr --concurrency=1 --loglevel=info
celery -A app.celery_app.celery_app worker -Q tables,embeddings --concurrency=2 --loglevel=info
```

**3. Frontend (in a second terminal)**
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173`. Vite automatically proxies `/api` requests to `http://localhost:8000`.

---

## 10. How to Upload Documents & Test Q&A

1. Open the app (`http://localhost:5173` locally or `http://localhost:3000` in Docker).
2. On the **Documents** tab:
   - Choose a PDF (for example any file from `sample_docs/`).
   - Optionally fill in **Company Name** (e.g., `Apex Technologies`) and **Fiscal Year** (`2024`).
   - Click **Upload & Ingest**.
   - Click **Inspect** on any row to view **Pages**, **Tables**, **Figures**, **Entities**, **Checkpoints**, and **Warnings**.
3. Switch to the **Citation Q&A** tab:
   - Click any sample prompt chip or type your own question (numerical, comparison, risk, or out-of-domain trap).
   - Watch the answer and citations **stream** in real time.
   - Click any citation card on the right to jump the **PDF.js viewer** on the left to the exact page and highlight the supporting region.
4. Switch to the **Monitoring** tab to inspect live processing time, query latency, API token usage, failure rate %, RPM/TPM usage, recent queries, and logs.

---

## 11. Running Automated Tests & Evaluation

**1. Backend Unit & Integration Tests (Pytest — 23 tests)**
```bash
backend\.venv\Scripts\python.exe -m pytest backend\tests -v
```
*(Or `pytest backend/tests -v` if the virtual environment is activated.) Covers upload/validation, checkpoint recovery, table/OCR heuristics, `gemini-embedding-2` Content wrapping & 768-dim count check, `pgvector` `cosine_distance` comparator, query-time lexical fallback, document-summary fallback, CORS trailing-slash trimming, SSE streaming, refusal traps, and storage backends.*

**2. Generate Sample Multi-Modal PDFs (optional — 5 PDFs already included in `sample_docs/`)**
```bash
backend\.venv\Scripts\python.exe backend\scripts\generate_sample_pdfs.py
```

**3. 12-Case Automated Q&A Evaluation Suite**
```bash
backend\.venv\Scripts\python.exe backend\scripts\run_evaluation.py
```
Reports are saved to [docs/evaluation_report.md](docs/evaluation_report.md) and [docs/evaluation_report.json](docs/evaluation_report.json). The script exits non-zero if any test fails.

**4. Frontend Type-Check, Build & Playwright E2E**
```bash
cd frontend
npx tsc --noEmit
npm run build
npx playwright install chromium   # one-time setup
npm run test:e2e
```

---

## 12. Common Errors & Troubleshooting

| Problem | Cause & Fix |
|---|---|
| `ModuleNotFoundError: No module named 'fitz'` | Dependencies aren't installed in your active Python interpreter. Create and activate `backend\.venv` and run `pip install -r backend\requirements.txt`. |
| Scanned page shows `warning` / `OCR failed` | `paddleocr` / `tesseract` isn't installed locally. Run via **Docker Compose** (which installs Tesseract) or uncomment `paddlepaddle` / `paddleocr` in `backend/requirements.txt`. |
| `Invalid PDF file: missing %PDF- header` | The uploaded file is not a valid PDF (e.g., renamed `.txt` or corrupted file). Upload a real PDF. |
| `Embedding dimension mismatch` | You changed `EMBEDDING_DIMENSION` or provider on an already-indexed document. Keep the same model/dimension or delete and re-upload documents after changing it. |
| Frontend cannot reach backend / `404 Not Found` | Ensure FastAPI is running on port `8000` (`http://localhost:8000/health`). In production, set `ALLOWED_ORIGINS` on Render (no trailing `/`; backend strips trailing slashes automatically) and `VITE_API_BASE_URL` on build (frontend trims whitespace/slashes automatically). |
| Windows `cmd.exe` adds a space to `VITE_API_BASE_URL` | Don't put a space before `&&`: use `set VITE_API_BASE_URL=https://docuverify-backend-hljz.onrender.com/api/v1&& npm run build&& npx wrangler deploy`. |
| First load takes 30–50s on Render | Render Free Tier sleeps after ~15 min of inactivity. Subsequent loads are fast thanks to batched `GROUP BY` document summary queries (6 SQL queries instead of N+1). |
| Q&A feels slow with `gemini-3.6-flash` | Gemini wording refinement can take 60s+ on free-tier/thinking models. Set `LLM_PROVIDER=mock` (keep `EMBEDDING_PROVIDER=gemini`) in Render for instant ~50–150ms verified answers using real `pgvector` search and PDF quotes. |
| SSE answer appears all at once in Docker/Nginx | Make sure `proxy_buffering off;` is enabled in `frontend/nginx.conf` (pre-configured in this repo). |
| Windows `npm run build` fails on `&` in folder path | Run `node node_modules/typescript/bin/tsc --noEmit` and `node node_modules/vite/bin/vite.js build` directly. |
| PostgreSQL migration fails with `type "vector" does not exist` | Ensure you use `pgvector/pgvector:pg16` (Docker Compose) or enable the `vector` extension on your Postgres host. |

---

## 13. Limitations & Future Improvements

- **PaddleOCR weight size**: `paddlepaddle` and `paddleocr` (~300 MB+) are commented out in `backend/requirements.txt` for fast local installs; uncomment them or install inside Docker when full PaddleOCR is required. (Tesseract works automatically inside Docker.)
- **In-process rate limiter**: `APIRateLimiter` tracks RPM/TPM inside each Python process memory. For strict global limits across many horizontally scaled containers, move sliding-window counters into Redis.
- **SQLite fallback**: Intended only for local dev/testing (does not have `pgvector` HNSW indexing). Use PostgreSQL + `pgvector` in production.
- **Verify-before-stream**: SSE streaming verifies all claims before emitting the final text chunks so hallucinated numbers never flash on screen. With a real LLM, time-to-first-token includes the verification step.
- **Future improvements**: Redis-backed global rate limiter, cross-encoder reranking, figure/chart value extraction via vision models, user authentication / RBAC per tenant, and automated CI/CD checks.
