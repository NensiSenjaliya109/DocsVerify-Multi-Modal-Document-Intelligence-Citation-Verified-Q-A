"""Relational & pgvector database models for Multi-Modal Document ETL & Q&A.

Includes all required tables:
- documents
- document_pages
- document_chunks
- extracted_tables
- table_rows
- table_cells
- extracted_figures
- ingestion_jobs
- processing_checkpoints
- citations
- queries
- query_citations
- processing_logs
Plus:
- api_usage_metrics (for monitoring RPM, TPM, token usage, failures, latency)
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.types import TypeDecorator

from app.config import get_settings
from app.database import Base

EMBEDDING_DIM = get_settings().embedding_dimension

try:
    from pgvector.sqlalchemy import Vector as PGVector
    HAS_PGVECTOR = True
except ImportError:
    HAS_PGVECTOR = False


class EmbeddingVector(TypeDecorator):
    """Stores pgvector Vector(dim) on PostgreSQL, JSON list[float] on SQLite."""

    impl = JSON
    cache_ok = True

    if HAS_PGVECTOR:
        class comparator_factory(PGVector.comparator_factory):
            """Expose pgvector operators (cosine_distance, l2_distance, etc.) on the ORM column."""

    def __init__(self, dim: int = EMBEDDING_DIM, **kwargs):
        super().__init__(**kwargs)
        self.dim = dim

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql" and HAS_PGVECTOR:
            return dialect.type_descriptor(PGVector(self.dim))
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return [float(x) for x in value]

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if hasattr(value, "tolist"):
            return [float(x) for x in value.tolist()]
        return [float(x) for x in value]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


class Document(Base):
    __tablename__ = "documents"

    id = Column(String(36), primary_key=True, default=new_uuid)
    filename = Column(String(255), nullable=False)
    original_filename = Column(String(255), nullable=False)
    file_path = Column(String(512), nullable=False)
    file_hash = Column(String(64), nullable=False, unique=True, index=True)
    file_size_bytes = Column(Integer, nullable=False)
    mime_type = Column(String(100), nullable=False, default="application/pdf")
    page_count = Column(Integer, nullable=False, default=0)

    # Company / metadata extracted or supplied
    company_name = Column(String(255), nullable=True, index=True)
    document_type = Column(String(100), nullable=True, index=True)  # e.g., 10-K, annual_report, paper
    fiscal_year = Column(Integer, nullable=True, index=True)
    title = Column(String(512), nullable=True)

    # Processing status
    status = Column(String(50), nullable=False, default="uploaded", index=True)
    # uploaded | queued | processing | completed | completed_with_warnings | failed
    current_stage = Column(String(100), nullable=True, default="uploaded")
    progress_percent = Column(Float, nullable=False, default=0.0)
    processing_duration_ms = Column(Integer, nullable=True)
    total_tokens_used = Column(Integer, nullable=False, default=0)
    embedding_model = Column(String(120), nullable=True)
    embedding_dimension = Column(Integer, nullable=True)

    warnings = Column(JSON, nullable=False, default=list)
    error_message = Column(Text, nullable=True)
    metadata_json = Column(JSON, nullable=False, default=dict)

    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    # Relationships
    pages = relationship("DocumentPage", back_populates="document", cascade="all, delete-orphan")
    chunks = relationship("DocumentChunk", back_populates="document", cascade="all, delete-orphan")
    tables = relationship("ExtractedTable", back_populates="document", cascade="all, delete-orphan")
    figures = relationship("ExtractedFigure", back_populates="document", cascade="all, delete-orphan")
    jobs = relationship("IngestionJob", back_populates="document", cascade="all, delete-orphan")
    checkpoints = relationship("ProcessingCheckpoint", back_populates="document", cascade="all, delete-orphan")
    logs = relationship("ProcessingLog", back_populates="document", cascade="all, delete-orphan")


class DocumentPage(Base):
    __tablename__ = "document_pages"
    __table_args__ = (
        UniqueConstraint("document_id", "page_number", name="uq_doc_page_number"),
        Index("ix_doc_pages_doc_status", "document_id", "status"),
    )

    id = Column(String(36), primary_key=True, default=new_uuid)
    document_id = Column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    page_number = Column(Integer, nullable=False)  # 1-indexed
    width = Column(Float, nullable=False, default=0.0)
    height = Column(Float, nullable=False, default=0.0)
    rotation = Column(Integer, nullable=False, default=0)

    is_scanned = Column(Boolean, nullable=False, default=False)
    extraction_method = Column(String(80), nullable=False, default="pymupdf")  # pymupdf | ocr_tesseract | ocr_paddleocr | mixed | failed
    confidence_score = Column(Float, nullable=True)
    raw_text = Column(Text, nullable=True)
    char_count = Column(Integer, nullable=False, default=0)
    has_tables = Column(Boolean, nullable=False, default=False)
    has_figures = Column(Boolean, nullable=False, default=False)

    status = Column(String(50), nullable=False, default="pending")  # pending | processing | completed | warning | failed
    needs_review = Column(Boolean, nullable=False, default=False)
    warnings = Column(JSON, nullable=False, default=list)
    error_message = Column(Text, nullable=True)
    blocks_json = Column(JSON, nullable=False, default=list)  # [{text, bbox, block_no, column}]
    page_image_path = Column(String(512), nullable=True)

    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    document = relationship("Document", back_populates="pages")
    chunks = relationship("DocumentChunk", back_populates="page", cascade="all, delete-orphan")
    tables = relationship("ExtractedTable", back_populates="page", cascade="all, delete-orphan")
    figures = relationship("ExtractedFigure", back_populates="page", cascade="all, delete-orphan")


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "page_number", "chunk_index", "source_type", name="uq_chunk_idempotent"),
        Index("ix_chunks_doc_page_type", "document_id", "page_number", "source_type"),
    )

    id = Column(String(36), primary_key=True, default=new_uuid)
    document_id = Column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    page_id = Column(String(36), ForeignKey("document_pages.id", ondelete="CASCADE"), nullable=True, index=True)
    page_number = Column(Integer, nullable=False, index=True)
    chunk_index = Column(Integer, nullable=False, default=0)

    source_type = Column(String(32), nullable=False, default="text", index=True)  # text | table | figure
    content = Column(Text, nullable=False)
    normalized_content = Column(Text, nullable=True)
    bbox = Column(JSON, nullable=True)  # [x0, y0, x1, y1] in PDF points (top-left origin normalized)
    extraction_method = Column(String(80), nullable=False, default="pymupdf")
    confidence_score = Column(Float, nullable=True)
    token_count = Column(Integer, nullable=False, default=0)

    table_id = Column(String(36), ForeignKey("extracted_tables.id", ondelete="SET NULL"), nullable=True)
    figure_id = Column(String(36), ForeignKey("extracted_figures.id", ondelete="SET NULL"), nullable=True)

    embedding_model = Column(String(120), nullable=True)
    embedding_dimension = Column(Integer, nullable=True)
    embedding = Column(EmbeddingVector(EMBEDDING_DIM), nullable=True)
    metadata_json = Column(JSON, nullable=False, default=dict)

    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)

    document = relationship("Document", back_populates="chunks")
    page = relationship("DocumentPage", back_populates="chunks")


class ExtractedTable(Base):
    __tablename__ = "extracted_tables"
    __table_args__ = (
        UniqueConstraint("document_id", "page_number", "table_index", name="uq_doc_page_table_idx"),
        Index("ix_tables_doc_page", "document_id", "page_number"),
    )

    id = Column(String(36), primary_key=True, default=new_uuid)
    document_id = Column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    page_id = Column(String(36), ForeignKey("document_pages.id", ondelete="CASCADE"), nullable=True, index=True)
    page_number = Column(Integer, nullable=False, index=True)
    table_index = Column(Integer, nullable=False, default=0)

    title = Column(String(512), nullable=True)
    headers = Column(JSON, nullable=False, default=list)  # list[str]
    row_count = Column(Integer, nullable=False, default=0)
    col_count = Column(Integer, nullable=False, default=0)
    bbox = Column(JSON, nullable=True)  # [x0, y0, x1, y1]
    extraction_method = Column(String(80), nullable=False, default="pdfplumber")
    confidence_score = Column(Float, nullable=True)

    # Multi-page table continuation tracking
    parent_table_id = Column(String(36), ForeignKey("extracted_tables.id", ondelete="SET NULL"), nullable=True, index=True)
    is_continuation = Column(Boolean, nullable=False, default=False)
    continuation_confidence = Column(Float, nullable=True)
    continuation_uncertain = Column(Boolean, nullable=False, default=False)
    start_page = Column(Integer, nullable=True)
    end_page = Column(Integer, nullable=True)

    needs_review = Column(Boolean, nullable=False, default=False)
    warnings = Column(JSON, nullable=False, default=list)
    raw_json = Column(JSON, nullable=False, default=list)

    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)

    document = relationship("Document", back_populates="tables")
    page = relationship("DocumentPage", back_populates="tables")
    rows = relationship("TableRow", back_populates="table", cascade="all, delete-orphan", order_by="TableRow.row_index")


class TableRow(Base):
    __tablename__ = "table_rows"
    __table_args__ = (
        UniqueConstraint("table_id", "row_index", name="uq_table_row_index"),
        Index("ix_table_rows_table_page", "table_id", "page_number"),
    )

    id = Column(String(36), primary_key=True, default=new_uuid)
    table_id = Column(String(36), ForeignKey("extracted_tables.id", ondelete="CASCADE"), nullable=False, index=True)
    document_id = Column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    page_number = Column(Integer, nullable=False)
    row_index = Column(Integer, nullable=False)  # preserves row order across continuations
    is_header = Column(Boolean, nullable=False, default=False)
    row_label = Column(String(512), nullable=True, index=True)
    bbox = Column(JSON, nullable=True)
    raw_values = Column(JSON, nullable=False, default=list)

    table = relationship("ExtractedTable", back_populates="rows")
    cells = relationship("TableCell", back_populates="row", cascade="all, delete-orphan", order_by="TableCell.col_index")


class TableCell(Base):
    __tablename__ = "table_cells"
    __table_args__ = (
        UniqueConstraint("row_id", "col_index", name="uq_row_col_index"),
        Index("ix_table_cells_lookup", "document_id", "header_name", "numeric_value"),
    )

    id = Column(String(36), primary_key=True, default=new_uuid)
    table_id = Column(String(36), ForeignKey("extracted_tables.id", ondelete="CASCADE"), nullable=False, index=True)
    row_id = Column(String(36), ForeignKey("table_rows.id", ondelete="CASCADE"), nullable=False, index=True)
    document_id = Column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    page_number = Column(Integer, nullable=False, index=True)
    row_index = Column(Integer, nullable=False)
    col_index = Column(Integer, nullable=False)

    header_name = Column(String(255), nullable=True, index=True)
    row_label = Column(String(512), nullable=True, index=True)
    raw_value = Column(Text, nullable=False, default="")
    numeric_value = Column(Float, nullable=True, index=True)
    unit = Column(String(64), nullable=True)  # e.g., USD, %, millions, billions
    fiscal_year = Column(Integer, nullable=True, index=True)
    bbox = Column(JSON, nullable=True)
    confidence_score = Column(Float, nullable=True)

    row = relationship("TableRow", back_populates="cells")


class ExtractedFigure(Base):
    __tablename__ = "extracted_figures"
    __table_args__ = (
        UniqueConstraint("document_id", "page_number", "figure_index", name="uq_doc_page_figure_idx"),
    )

    id = Column(String(36), primary_key=True, default=new_uuid)
    document_id = Column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    page_id = Column(String(36), ForeignKey("document_pages.id", ondelete="CASCADE"), nullable=True, index=True)
    page_number = Column(Integer, nullable=False, index=True)
    figure_index = Column(Integer, nullable=False, default=0)

    figure_type = Column(String(64), nullable=False, default="figure")  # figure | chart | image | vector_graphic
    caption = Column(Text, nullable=True)
    reference_label = Column(String(120), nullable=True)  # e.g., "Figure 1", "Chart 2"
    image_path = Column(String(512), nullable=True)
    ocr_text = Column(Text, nullable=True)
    bbox = Column(JSON, nullable=True)
    width = Column(Integer, nullable=True)
    height = Column(Integer, nullable=True)
    extraction_method = Column(String(80), nullable=False, default="pymupdf")
    confidence_score = Column(Float, nullable=True)
    needs_review = Column(Boolean, nullable=False, default=False)
    warnings = Column(JSON, nullable=False, default=list)

    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)

    document = relationship("Document", back_populates="figures")
    page = relationship("DocumentPage", back_populates="figures")


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"
    __table_args__ = (
        Index("ix_ingestion_jobs_doc_status", "document_id", "status"),
    )

    id = Column(String(36), primary_key=True, default=new_uuid)
    document_id = Column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    celery_task_id = Column(String(120), nullable=True, index=True)
    status = Column(String(50), nullable=False, default="queued", index=True)
    # queued | running | completed | completed_with_warnings | failed | cancelled
    current_stage = Column(String(100), nullable=True, default="queued")
    total_pages = Column(Integer, nullable=False, default=0)
    processed_pages = Column(Integer, nullable=False, default=0)
    failed_pages = Column(Integer, nullable=False, default=0)
    retry_count = Column(Integer, nullable=False, default=0)
    idempotency_key = Column(String(128), nullable=True, index=True)

    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    duration_ms = Column(Integer, nullable=True)
    error_message = Column(Text, nullable=True)
    summary_json = Column(JSON, nullable=False, default=dict)

    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    document = relationship("Document", back_populates="jobs")
    checkpoints = relationship("ProcessingCheckpoint", back_populates="job", cascade="all, delete-orphan")


class ProcessingCheckpoint(Base):
    __tablename__ = "processing_checkpoints"
    __table_args__ = (
        UniqueConstraint("document_id", "page_number", "stage", name="uq_doc_page_stage_checkpoint"),
        Index("ix_checkpoints_doc_status", "document_id", "status"),
    )

    id = Column(String(36), primary_key=True, default=new_uuid)
    document_id = Column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    job_id = Column(String(36), ForeignKey("ingestion_jobs.id", ondelete="SET NULL"), nullable=True, index=True)
    page_number = Column(Integer, nullable=False, default=0)  # 0 for document-level stages
    stage = Column(String(64), nullable=False)
    # text_extraction | ocr | table_extraction | figure_extraction | normalization | embedding | multi_page_table_merge
    status = Column(String(40), nullable=False, default="pending", index=True)
    # pending | running | completed | failed | skipped
    retry_count = Column(Integer, nullable=False, default=0)
    max_retries = Column(Integer, nullable=False, default=3)
    duration_ms = Column(Integer, nullable=True)
    error_message = Column(Text, nullable=True)
    worker_id = Column(String(120), nullable=True)
    result_metadata = Column(JSON, nullable=False, default=dict)

    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    document = relationship("Document", back_populates="checkpoints")
    job = relationship("IngestionJob", back_populates="checkpoints")


class Citation(Base):
    __tablename__ = "citations"
    __table_args__ = (
        Index("ix_citations_doc_page", "document_id", "page_number"),
    )

    id = Column(String(36), primary_key=True, default=new_uuid)
    document_id = Column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    document_name = Column(String(255), nullable=False)
    page_number = Column(Integer, nullable=False)
    source_type = Column(String(32), nullable=False)  # text | table | cell | figure
    chunk_id = Column(String(36), ForeignKey("document_chunks.id", ondelete="SET NULL"), nullable=True)
    table_id = Column(String(36), ForeignKey("extracted_tables.id", ondelete="SET NULL"), nullable=True)
    cell_id = Column(String(36), ForeignKey("table_cells.id", ondelete="SET NULL"), nullable=True)
    figure_id = Column(String(36), ForeignKey("extracted_figures.id", ondelete="SET NULL"), nullable=True)

    evidence_text = Column(Text, nullable=False)
    bbox = Column(JSON, nullable=True)  # [x0, y0, x1, y1]
    page_width = Column(Float, nullable=True)
    page_height = Column(Float, nullable=True)
    associated_claim = Column(Text, nullable=False)

    # Verification results
    verified = Column(Boolean, nullable=False, default=False)
    verification_status = Column(String(40), nullable=False, default="pending")
    # verified | unverified | rejected | calculation_verified
    verification_reason = Column(Text, nullable=True)
    calculation_method = Column(Text, nullable=True)
    confidence_score = Column(Float, nullable=True)

    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class QueryRecord(Base):
    __tablename__ = "queries"

    id = Column(String(36), primary_key=True, default=new_uuid)
    question = Column(Text, nullable=False)
    question_type = Column(String(40), nullable=False, default="semantic", index=True)
    # semantic | numerical | comparison | hybrid | unanswerable
    retrieval_strategy = Column(String(60), nullable=False, default="vector")
    # vector | sql | hybrid | none
    document_filter = Column(JSON, nullable=False, default=list)
    page_filter = Column(JSON, nullable=False, default=list)

    answer = Column(Text, nullable=False)
    claims_json = Column(JSON, nullable=False, default=list)
    calculations_json = Column(JSON, nullable=False, default=list)
    insufficient_evidence = Column(Boolean, nullable=False, default=False)
    verification_passed = Column(Boolean, nullable=False, default=False)
    verification_summary = Column(JSON, nullable=False, default=dict)

    latency_ms = Column(Integer, nullable=False, default=0)
    prompt_tokens = Column(Integer, nullable=False, default=0)
    completion_tokens = Column(Integer, nullable=False, default=0)
    total_tokens = Column(Integer, nullable=False, default=0)
    llm_provider = Column(String(64), nullable=True)
    llm_model = Column(String(120), nullable=True)
    error_message = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)

    query_citations = relationship("QueryCitation", back_populates="query", cascade="all, delete-orphan")


class QueryCitation(Base):
    __tablename__ = "query_citations"
    __table_args__ = (
        UniqueConstraint("query_id", "citation_id", name="uq_query_citation"),
    )

    id = Column(String(36), primary_key=True, default=new_uuid)
    query_id = Column(String(36), ForeignKey("queries.id", ondelete="CASCADE"), nullable=False, index=True)
    citation_id = Column(String(36), ForeignKey("citations.id", ondelete="CASCADE"), nullable=False, index=True)
    claim_index = Column(Integer, nullable=False, default=0)
    relevance_score = Column(Float, nullable=True)

    query = relationship("QueryRecord", back_populates="query_citations")
    citation = relationship("Citation")


class ProcessingLog(Base):
    __tablename__ = "processing_logs"
    __table_args__ = (
        Index("ix_processing_logs_doc_level", "document_id", "level"),
    )

    id = Column(String(36), primary_key=True, default=new_uuid)
    document_id = Column(String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=True, index=True)
    job_id = Column(String(36), ForeignKey("ingestion_jobs.id", ondelete="SET NULL"), nullable=True, index=True)
    page_number = Column(Integer, nullable=True)
    stage = Column(String(64), nullable=True)
    level = Column(String(20), nullable=False, default="INFO")  # INFO | WARNING | ERROR
    message = Column(Text, nullable=False)
    details_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)

    document = relationship("Document", back_populates="logs")


class ApiUsageMetric(Base):
    __tablename__ = "api_usage_metrics"
    __table_args__ = (
        Index("ix_api_usage_created_provider", "created_at", "provider"),
    )

    id = Column(String(36), primary_key=True, default=new_uuid)
    provider = Column(String(64), nullable=False)
    operation = Column(String(64), nullable=False)  # llm_generate | embed | ocr
    model = Column(String(120), nullable=True)
    document_id = Column(String(36), ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True)
    query_id = Column(String(36), ForeignKey("queries.id", ondelete="SET NULL"), nullable=True, index=True)
    prompt_tokens = Column(Integer, nullable=False, default=0)
    completion_tokens = Column(Integer, nullable=False, default=0)
    total_tokens = Column(Integer, nullable=False, default=0)
    latency_ms = Column(Integer, nullable=False, default=0)
    success = Column(Boolean, nullable=False, default=True)
    retry_count = Column(Integer, nullable=False, default=0)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
