"""Pydantic request/response schemas for API endpoints."""

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class DocumentSummary(BaseModel):
    id: str
    filename: str
    original_filename: str
    file_size_bytes: int
    page_count: int
    company_name: Optional[str] = None
    document_type: Optional[str] = None
    fiscal_year: Optional[int] = None
    title: Optional[str] = None
    status: str
    current_stage: Optional[str] = None
    progress_percent: float
    processing_duration_ms: Optional[int] = None
    total_tokens_used: int = 0
    embedding_model: Optional[str] = None
    embedding_dimension: Optional[int] = None
    warnings: List[str] = Field(default_factory=list)
    error_message: Optional[str] = None
    table_count: int = 0
    figure_count: int = 0
    failed_page_count: int = 0
    failed_checkpoint_count: int = 0
    warning_page_count: int = 0
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class PageDetail(BaseModel):
    id: str
    page_number: int
    width: float
    height: float
    is_scanned: bool
    extraction_method: str
    confidence_score: Optional[float] = None
    char_count: int
    has_tables: bool
    has_figures: bool
    status: str
    needs_review: bool
    warnings: List[str] = Field(default_factory=list)
    error_message: Optional[str] = None
    raw_text: Optional[str] = None

    model_config = {"from_attributes": True}


class TableCellSchema(BaseModel):
    id: str
    row_index: int
    col_index: int
    header_name: Optional[str] = None
    row_label: Optional[str] = None
    raw_value: str
    numeric_value: Optional[float] = None
    unit: Optional[str] = None
    fiscal_year: Optional[int] = None
    bbox: Optional[List[float]] = None

    model_config = {"from_attributes": True}


class TableDetail(BaseModel):
    id: str
    document_id: str
    page_number: int
    table_index: int
    title: Optional[str] = None
    headers: List[str] = Field(default_factory=list)
    row_count: int
    col_count: int
    bbox: Optional[List[float]] = None
    extraction_method: str
    confidence_score: Optional[float] = None
    parent_table_id: Optional[str] = None
    is_continuation: bool = False
    continuation_confidence: Optional[float] = None
    continuation_uncertain: bool = False
    start_page: Optional[int] = None
    end_page: Optional[int] = None
    needs_review: bool = False
    warnings: List[str] = Field(default_factory=list)
    raw_json: List[List[str]] = Field(default_factory=list)

    model_config = {"from_attributes": True}


class FigureDetail(BaseModel):
    id: str
    document_id: str
    page_number: int
    figure_index: int
    figure_type: str
    caption: Optional[str] = None
    reference_label: Optional[str] = None
    image_path: Optional[str] = None
    ocr_text: Optional[str] = None
    bbox: Optional[List[float]] = None
    width: Optional[int] = None
    height: Optional[int] = None
    extraction_method: str
    confidence_score: Optional[float] = None
    needs_review: bool = False
    warnings: List[str] = Field(default_factory=list)

    model_config = {"from_attributes": True}


class CheckpointSchema(BaseModel):
    id: str
    document_id: str
    job_id: Optional[str] = None
    page_number: int
    stage: str
    status: str
    retry_count: int
    max_retries: int
    duration_ms: Optional[int] = None
    error_message: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class IngestionJobSchema(BaseModel):
    id: str
    document_id: str
    celery_task_id: Optional[str] = None
    status: str
    current_stage: Optional[str] = None
    total_pages: int
    processed_pages: int
    failed_pages: int
    retry_count: int
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    duration_ms: Optional[int] = None
    error_message: Optional[str] = None
    summary_json: Dict[str, Any] = Field(default_factory=dict)

    model_config = {"from_attributes": True}


class ProcessingLogSchema(BaseModel):
    id: str
    document_id: Optional[str] = None
    page_number: Optional[int] = None
    stage: Optional[str] = None
    level: str
    message: str
    details_json: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

    model_config = {"from_attributes": True}


class DocumentDetailResponse(DocumentSummary):
    pages: List[PageDetail] = Field(default_factory=list)
    tables: List[TableDetail] = Field(default_factory=list)
    figures: List[FigureDetail] = Field(default_factory=list)
    checkpoints: List[CheckpointSchema] = Field(default_factory=list)
    latest_job: Optional[IngestionJobSchema] = None
    entities: Dict[str, List[str]] = Field(default_factory=dict)


class UploadResponse(BaseModel):
    document_id: str
    job_id: Optional[str] = None
    filename: str
    status: str
    duplicate: bool = False
    message: str


class RetryRequest(BaseModel):
    pages: Optional[List[int]] = None
    stages: Optional[List[str]] = None
    force: bool = False


class AskRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=2000)
    document_ids: Optional[List[str]] = None
    page_numbers: Optional[List[int]] = None
    top_k: int = Field(default=8, ge=1, le=20)


class CitationResponse(BaseModel):
    id: str
    document_id: str
    document_name: str
    page_number: int
    source_type: str
    chunk_id: Optional[str] = None
    table_id: Optional[str] = None
    cell_id: Optional[str] = None
    figure_id: Optional[str] = None
    evidence_text: str
    bbox: Optional[List[float]] = None
    page_width: Optional[float] = None
    page_height: Optional[float] = None
    associated_claim: str
    verified: bool
    verification_status: str
    verification_reason: Optional[str] = None
    calculation_method: Optional[str] = None
    confidence_score: Optional[float] = None

    model_config = {"from_attributes": True}


class ClaimItem(BaseModel):
    claim: str
    verified: bool
    citation_ids: List[str] = Field(default_factory=list)
    calculation_method: Optional[str] = None
    rejection_reason: Optional[str] = None


class AskResponse(BaseModel):
    query_id: str
    question: str
    question_type: str
    retrieval_strategy: str
    answer: str
    insufficient_evidence: bool
    verification_passed: bool
    verification_summary: Dict[str, Any] = Field(default_factory=dict)
    claims: List[ClaimItem] = Field(default_factory=list)
    calculations: List[Dict[str, Any]] = Field(default_factory=list)
    citations: List[CitationResponse] = Field(default_factory=list)
    latency_ms: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    llm_provider: Optional[str] = None
    llm_model: Optional[str] = None


class MonitoringOverviewResponse(BaseModel):
    total_documents: int
    completed_documents: int
    failed_documents: int
    processing_documents: int
    total_pages_processed: int
    total_tables_extracted: int
    total_figures_extracted: int
    total_chunks: int
    total_queries: int
    avg_processing_duration_ms: float
    avg_query_latency_ms: float
    total_api_calls: int
    total_tokens_used: int
    total_api_failures: int
    failure_rate_percent: float = 0.0
    total_retries: int
    current_rpm: int
    current_tpm: int
    rpm_limit: int
    tpm_limit: int
    extraction_warnings_count: int
    failed_checkpoints_count: int
    documents_status: List[Dict[str, Any]] = Field(default_factory=list)
    recent_logs: List[ProcessingLogSchema] = Field(default_factory=list)
    recent_queries: List[Dict[str, Any]] = Field(default_factory=list)
