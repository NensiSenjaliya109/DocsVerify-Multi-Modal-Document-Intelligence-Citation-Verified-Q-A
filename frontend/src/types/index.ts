export interface DocumentSummary {
  id: string
  filename: string
  original_filename: string
  file_size_bytes: number
  page_count: number
  company_name?: string | null
  document_type?: string | null
  fiscal_year?: number | null
  title?: string | null
  status: string
  current_stage?: string | null
  progress_percent: number
  processing_duration_ms?: number | null
  total_tokens_used: number
  embedding_model?: string | null
  embedding_dimension?: number | null
  warnings: string[]
  error_message?: string | null
  table_count: number
  figure_count: number
  failed_page_count: number
  failed_checkpoint_count: number
  warning_page_count: number
  created_at: string
  updated_at: string
}

export interface PageDetail {
  id: string
  page_number: number
  width: number
  height: number
  is_scanned: boolean
  extraction_method: string
  confidence_score?: number | null
  char_count: number
  has_tables: boolean
  has_figures: boolean
  status: string
  needs_review: boolean
  warnings: string[]
  error_message?: string | null
  raw_text?: string | null
}

export interface TableDetail {
  id: string
  document_id: string
  page_number: number
  table_index: number
  title?: string | null
  headers: string[]
  row_count: number
  col_count: number
  bbox?: number[] | null
  extraction_method: string
  confidence_score?: number | null
  parent_table_id?: string | null
  is_continuation: boolean
  continuation_confidence?: number | null
  continuation_uncertain: boolean
  start_page?: number | null
  end_page?: number | null
  needs_review: boolean
  warnings: string[]
  raw_json: string[][]
}

export interface FigureDetail {
  id: string
  document_id: string
  page_number: number
  figure_index: number
  figure_type: string
  caption?: string | null
  reference_label?: string | null
  image_path?: string | null
  ocr_text?: string | null
  bbox?: number[] | null
  width?: number | null
  height?: number | null
  extraction_method: string
  confidence_score?: number | null
  needs_review: boolean
  warnings: string[]
}

export interface CheckpointItem {
  id: string
  document_id: string
  job_id?: string | null
  page_number: number
  stage: string
  status: string
  retry_count: number
  max_retries: number
  duration_ms?: number | null
  error_message?: string | null
}

export interface ProcessingLogItem {
  id: string
  document_id?: string | null
  page_number?: number | null
  stage?: string | null
  level: string
  message: string
  details_json: Record<string, unknown>
  created_at: string
}

export interface DocumentDetail extends DocumentSummary {
  pages: PageDetail[]
  tables: TableDetail[]
  figures: FigureDetail[]
  checkpoints: CheckpointItem[]
  entities: Record<string, string[]>
}

export interface CitationItem {
  id: string
  document_id: string
  document_name: string
  page_number: number
  source_type: 'text' | 'table' | 'cell' | 'figure'
  chunk_id?: string | null
  table_id?: string | null
  cell_id?: string | null
  figure_id?: string | null
  evidence_text: string
  bbox?: number[] | null
  page_width?: number | null
  page_height?: number | null
  associated_claim: string
  verified: boolean
  verification_status: string
  verification_reason?: string | null
  calculation_method?: string | null
  confidence_score?: number | null
}

export interface ClaimItem {
  claim: string
  verified: boolean
  citation_ids: string[]
  calculation_method?: string | null
  rejection_reason?: string | null
}

export interface AskResponse {
  query_id: string
  question: string
  question_type: string
  retrieval_strategy: string
  answer: string
  insufficient_evidence: boolean
  verification_passed: boolean
  verification_summary: Record<string, unknown>
  claims: ClaimItem[]
  calculations: Record<string, unknown>[]
  citations: CitationItem[]
  latency_ms: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  llm_provider?: string | null
  llm_model?: string | null
}

export interface MonitoringOverview {
  total_documents: number
  completed_documents: number
  failed_documents: number
  processing_documents: number
  total_pages_processed: number
  total_tables_extracted: number
  total_figures_extracted: number
  total_chunks: number
  total_queries: number
  avg_processing_duration_ms: number
  avg_query_latency_ms: number
  total_api_calls: number
  total_tokens_used: number
  total_api_failures: number
  failure_rate_percent: number
  total_retries: number
  current_rpm: number
  current_tpm: number
  rpm_limit: number
  tpm_limit: number
  extraction_warnings_count: number
  failed_checkpoints_count: number
  documents_status: Array<{
    id: string
    filename: string
    company_name?: string | null
    status: string
    current_stage?: string | null
    progress_percent: number
    page_count: number
    duration_ms?: number | null
    tokens_used: number
    warnings_count: number
  }>
  recent_logs: ProcessingLogItem[]
  recent_queries: Array<{
    id: string
    question: string
    question_type: string
    retrieval_strategy: string
    latency_ms: number
    total_tokens: number
    insufficient_evidence: boolean
    verification_passed: boolean
    created_at: string
  }>
}
