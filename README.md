# DocuVerify — Multi-Modal Document ETL & Citation-Verified Q&A System

A production-minded full-stack application for ingesting complex multi-page PDFs (multi-column text, financial tables, multi-page table continuations, embedded charts/figures, and scanned pages via OCR), retrieving evidence with hybrid vector + parameterized SQL search, and answering questions with claim-level verified citations highlighted directly inside an interactive PDF.js viewer.

## Features

- **Multi-Modal Extraction**: PyMuPDF (text + multi-column layout + figures), pdfplumber (structured tables + cell bounding boxes + multi-page continuation tracking), and configurable OCR (**PaddleOCR** default, Tesseract fallback).
- **Checkpoint-Resumable Async Workers**: Celery + Redis with dedicated queues (`ingestion`, `ocr`, `tables`, `embeddings`), exponential backoff retries, SHA-256 deduplication, and page/stage-level checkpoints so failures resume cleanly without restarting from page 1.
- **Database Schema (PostgreSQL + pgvector)**: All 13+ relational tables (`documents`, `document_pages`, `document_chunks`, `extracted_tables`, `table_rows`, `table_cells`, `extracted_figures`, `ingestion_jobs`, `processing_checkpoints`, `citations`, `queries`, `query_citations`, `processing_logs`, `api_usage_metrics`) with Alembic migrations.
- **Pluggable File Storage**: Supports local disk (`STORAGE_BACKEND=local`) or **Supabase Storage** (`STORAGE_BACKEND=supabase`) with local caching for PDF parsing.
- **Hybrid Retrieval & Citation Verification**: Deterministic query classifier routing between pgvector cosine search and safe parameterized ORM SQL over `table_cells`, deterministic financial calculations (YoY change, operating margin), and claim-level verification rejecting unsupported claims/hallucinations.
- **Interactive Split-Screen UI**: React + TypeScript + Vite + Tailwind CSS + PDF.js viewer that opens the cited PDF, navigates to the exact page, and highlights the bounding box.
- **Monitoring & Rate Limiting**: Tracks RPM/TPM, token usage, API failures, retries, processing duration, query latency, and extraction warnings.

## Tech Stack

| Layer | Technology |
|---|---|
| Frontend | React + TypeScript + Vite |
| Styling | Tailwind CSS |
| PDF Viewer | PDF.js |
| Backend | Python + FastAPI |
| PDF Extraction | PyMuPDF |
| Table Extraction | pdfplumber |
| OCR | PaddleOCR (default), Tesseract (optional fallback) |
| Database & Vector Search | PostgreSQL + pgvector |
| Background Jobs & Queue | Celery + Redis |
| AI Model | Gemini API (`google-genai`) |
| File Storage | Local storage / Supabase Storage |
| Hosting | Cloudflare Pages (frontend) + Render (backend & workers) |
| Testing | Pytest (backend) + Playwright (frontend E2E) |

## Quick Start with Docker Compose (Recommended)

```bash
cp .env.example .env
# Edit .env and add your GEMINI_API_KEY (or set LLM_PROVIDER=mock / EMBEDDING_PROVIDER=mock for offline testing)
docker compose up --build
```

Services started:
- Frontend (Nginx + React + PDF.js): `http://localhost:3000`
- Backend API (FastAPI + Swagger): `http://localhost:8000/docs`
- PostgreSQL + pgvector: `localhost:5432`
- Redis: `localhost:6379`
- Celery workers: `worker_default`, `worker_ocr`, `worker_tables`

## Local Development (Without Docker)

### Backend
```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
# Uses SQLite fallback & eager tasks when Postgres/Redis are not running:
uvicorn app.main:app --reload --port 8000
```

### Frontend
```bash
cd frontend
npm install
npm run dev
# Opens at http://localhost:5173 (proxies /api to http://localhost:8000)
```

### Generate Sample Multi-Modal PDFs & Run Evaluation
```bash
python backend/scripts/generate_sample_pdfs.py
python backend/scripts/run_evaluation.py
```

### Run Tests

Backend (Pytest):
```bash
pytest backend/tests -v
```

Frontend E2E (Playwright):
```bash
cd frontend
npm install
npx playwright install chromium
npm run test:e2e
```

## Cloud Deployment (Cloudflare Pages + Render + Supabase)

### Backend & Workers on Render
1. Push this repository to GitHub (see commands below).
2. In Render, click **New → Blueprint** and select `render.yaml` (`docuverify-postgres`, `docuverify-redis`, `docuverify-backend`, and `docuverify-worker`).
3. Set the required secrets in Render: `GEMINI_API_KEY`, `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, and `ALLOWED_ORIGINS` (your Cloudflare Pages URL).
4. Note: Ensure the `pgvector` extension is enabled on the Render PostgreSQL instance (Alembic runs `CREATE EXTENSION IF NOT EXISTS vector;`).

### Frontend on Cloudflare Pages
1. Create a new Pages project connected to your GitHub repo.
2. Build settings:
   - Root directory: `frontend`
   - Build command: `npm run build`
   - Build output directory: `dist`
3. Add environment variable: `VITE_API_BASE_URL=https://<your-render-backend>.onrender.com/api/v1`.
4. SPA routing is pre-configured via `frontend/public/_redirects`.

### Push to GitHub (Manual)
```bash
git init
git add .
git commit -m "Initial DocuVerify multi-modal ETL and citation-verified Q&A system"
git branch -M main
git remote add origin <your-github-repo-url>
git push -u origin main
```

## Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md) — System design, ETL pipeline, hybrid retrieval, and coordinate mapping.
- [API.md](API.md) — Complete REST API reference.
- [TESTING.md](TESTING.md) — Test coverage, failure scenario tests, and evaluation summary.
- [docs/evaluation_report.md](docs/evaluation_report.md) — Generated 10-case Q&A evaluation report.

## Known Limitations & Assumptions

- **PaddleOCR** is configured as the default (`OCR_PROVIDER=paddleocr`), with Tesseract as an optional fallback (`OCR_PROVIDER=tesseract`). Because `paddlepaddle` + `paddleocr` wheels are large (~300 MB+), they are listed as commented optional dependencies in `backend/requirements.txt`; uncomment them (or run inside Docker) when deploying real OCR. Without an OCR engine installed locally, scanned pages are automatically detected and flagged with `needs_review=true` and an explicit warning.
- When `STORAGE_BACKEND=supabase`, PDFs are uploaded to Supabase Storage and cached locally on demand for PyMuPDF/pdfplumber processing. Note that Render free tier has ephemeral disks, so Supabase Storage is recommended in production.
- When `GEMINI_API_KEY` is not set (or `LLM_PROVIDER=mock`), the system uses deterministic local hash-based embeddings and grounded extractive synthesis so all pipelines, retrieval, citation verification, and UI flows remain testable offline.
- SQLite is supported only as a zero-setup local dev/test fallback; production deployments use PostgreSQL with `pgvector` HNSW indexing.
- On Windows paths containing `&`, `npm run build` invokes `tsc.cmd` through `cmd.exe`, which treats `&` as a command separator. Running `node node_modules/typescript/bin/tsc` and `node node_modules/vite/bin/vite.js build` avoids this shell issue.
