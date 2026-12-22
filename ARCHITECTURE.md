# Architecture — Multi-Modal Document ETL & Citation-Verified Q&A System

## 1. High-Level System Design

DocuVerify is built as a modular, production-minded pipeline separating ingestion, storage, hybrid retrieval, citation verification, and evidence viewing:

```mermaid
flowchart LR
    UI["React + TypeScript + PDF.js"] -->|REST API| API["FastAPI Backend"]
    API --> PG["PostgreSQL + pgvector"]
    API --> REDIS["Redis Broker"]
    REDIS --> W1["Celery: ingestion"]
    REDIS --> W2["Celery: ocr"]
    REDIS --> W3["Celery: tables & embeddings"]
    W1 --> PIPE["IngestionPipeline (PyMuPDF / pdfplumber / OCR)"]
    PIPE --> STORE["Local File Storage"]
    PIPE --> PG
    API --> QA["QAService + CitationVerifier"]
    QA --> HYB["HybridRetriever (Vector + Parameterized SQL)"]
    QA --> LLM["Configurable AI Provider (Gemini / Mock)"]
    HYB --> PG
```

## 2. Multi-Modal ETL & Checkpoint Recovery

Each document passes through idempotent, checkpointed stages persisted in `processing_checkpoints`:

1. **`text_extraction`**: Extracts text and layout blocks with bounding boxes using PyMuPDF. Detects two-column reading order and identifies scanned pages (low native char count + embedded image), routing them to OCR (Tesseract or PaddleOCR). Failures and low-confidence outputs are explicitly flagged with `needs_review=true` and warnings.
2. **`table_extraction`**: Uses `pdfplumber` (line-based strategy with text-alignment fallback) to extract tables, titles, headers, rows, and per-cell bounding boxes. Numeric values, units, and fiscal years are normalized into `table_rows` and `table_cells`.
3. **`figure_extraction`**: Extracts embedded charts/figures via PyMuPDF, saving images to local storage and matching nearby captions (`Figure 1`, `Chart 2`, etc.).
4. **`normalization`**: Groups layout blocks, tables, and figure captions into coherent `document_chunks` while preserving union bounding boxes and source provenance.
5. **`embedding`**: Generates vectors via the configurable AI provider layer (`GeminiAIProvider` or deterministic offline `MockAIProvider`). Guards strictly against mixing incompatible embedding dimensions or models (`EmbeddingProviderMismatchError`).
6. **`multi_page_table_merge`** (document-level): Compares consecutive-page tables. High-confidence matches (`>= 0.72`) are linked via `parent_table_id` while preserving row order and page provenance; uncertain matches (`0.55–0.71`) are flagged `continuation_uncertain=true` for human review rather than silently merged.

## 3. Hybrid Retrieval Design

Questions are classified deterministically in `query_classifier.py` into `semantic`, `numerical`, `comparison`, `hybrid`, or `unanswerable`:

- **Vector Retrieval** (`document_chunks`): Used for narrative, risk, strategy, and semantic questions. Combines dense cosine similarity (`pgvector` HNSW cosine index on PostgreSQL) with lexical overlap boosting for exact terminology.
- **Structured SQL Retrieval** (`table_cells`): Used for financial numbers, margins, and YoY/cross-company comparisons. Uses **strictly safe, read-only, ORM-parameterized queries** filtered by allowed document IDs, page numbers, metric hints, and fiscal years. Arbitrary LLM-generated SQL is never executed.
- **Hybrid Retrieval**: Combines both structured cell evidence and narrative chunks for complete answers.
- **Unanswerable Detection**: Out-of-domain or zero-evidence queries return a clear refusal stating the answer cannot be verified from the uploaded documents.

## 4. Citation Verification & Coordinate Mapping

Every claim is verified in `citation_verifier.py` before being returned:
1. Confirms the cited `document_id` and `page_number` exist in the database.
2. Checks evidence-text presence on the cited page.
3. Validates claim-to-evidence grounding and verifies numeric values match source evidence **or** a deterministic calculation (YoY change, operating margin) with preserved formula and input citations.
4. Rejects unsupported or contradictory claims.

In the frontend, `PdfEvidenceViewer.tsx` converts PyMuPDF/pdfplumber top-left PDF-point bounding boxes `[x0, y0, x1, y1]` to PDF.js canvas pixel coordinates using the ratio `viewport.width / sourcePageWidth` and `viewport.height / sourcePageHeight`.

## 5. Free-Tier API Limits & Reliability

- Sliding-window RPM/TPM rate limiter (`rate_limiter.py`) tracks live requests and tokens per minute.
- All LLM and embedding calls record latency, tokens, failures, and retries into `api_usage_metrics`.
- Separate Celery queues (`ingestion`, `ocr`, `tables`, `embeddings`) enable bounded concurrency and horizontal scaling.
- SHA-256 file hashing prevents duplicate uploads and makes ingestion idempotent.
