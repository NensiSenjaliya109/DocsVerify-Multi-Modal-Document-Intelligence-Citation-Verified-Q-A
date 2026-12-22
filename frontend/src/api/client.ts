import {
  AskResponse,
  DocumentDetail,
  DocumentSummary,
  MonitoringOverview,
} from '../types'

const BASE_URL = import.meta.env.VITE_API_BASE_URL || '/api/v1'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE_URL}${path}`, init)
  if (!res.ok) {
    let detail = `Request failed (${res.status})`
    try {
      const data = await res.json()
      if (data?.detail) detail = String(data.detail)
    } catch {
      // ignore parse failure
    }
    throw new Error(detail)
  }
  return res.json() as Promise<T>
}

export const api = {
  listDocuments: (): Promise<DocumentSummary[]> => request('/documents'),

  getDocument: (id: string): Promise<DocumentDetail> => request(`/documents/${id}`),

  getDocumentPdfUrl: (id: string): string => `${BASE_URL}/documents/${id}/file`,

  uploadDocument: async (
    file: File,
    meta: { company_name?: string; fiscal_year?: string; document_type?: string; title?: string }
  ) => {
    const form = new FormData()
    form.append('file', file)
    if (meta.company_name) form.append('company_name', meta.company_name)
    if (meta.fiscal_year) form.append('fiscal_year', meta.fiscal_year)
    if (meta.document_type) form.append('document_type', meta.document_type)
    if (meta.title) form.append('title', meta.title)
    return request<{
      document_id: string
      job_id?: string | null
      filename: string
      status: string
      duplicate: boolean
      message: string
    }>('/documents/upload', { method: 'POST', body: form })
  },

  retryDocument: (id: string, pages?: number[], force = false) =>
    request(`/documents/${id}/retry`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pages, force }),
    }),

  deleteDocument: (id: string) =>
    request(`/documents/${id}`, { method: 'DELETE' }),

  askQuestion: (question: string, document_ids?: string[]): Promise<AskResponse> =>
    request('/qa/ask', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        question,
        document_ids: document_ids && document_ids.length > 0 ? document_ids : undefined,
        top_k: 8,
      }),
    }),

  getQaHistory: (): Promise<AskResponse[]> => request('/qa/history'),

  getMonitoringOverview: (): Promise<MonitoringOverview> => request('/monitoring/overview'),
}
