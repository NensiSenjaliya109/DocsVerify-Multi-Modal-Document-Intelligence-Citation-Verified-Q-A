import React, { useEffect, useRef, useState } from 'react'
import { AlertTriangle, Eye, RotateCcw, Trash2, UploadCloud } from 'lucide-react'
import { api } from '../api/client'
import { DocumentSummary } from '../types'
import { DocumentDetailModal } from './DocumentDetailModal'
import { StatusBadge } from './StatusBadge'

interface Props {
  documents: DocumentSummary[]
  loading?: boolean
  onRefresh: () => void
  onOpenInQA: (docId: string) => void
}

export const DocumentLibrary: React.FC<Props> = ({ documents, loading = false, onRefresh, onOpenInQA }) => {
  const fileRef = useRef<HTMLInputElement | null>(null)
  const [company, setCompany] = useState('')
  const [fiscalYear, setFiscalYear] = useState('')
  const [uploading, setUploading] = useState(false)
  const [message, setMessage] = useState<{ text: string; type: 'ok' | 'warn' | 'err' } | null>(null)
  const [selectedDocId, setSelectedDocId] = useState<string | null>(null)

  // Auto-poll while any document is queued or actively processing
  useEffect(() => {
    const hasActive = documents.some((d) => d.status === 'queued' || d.status === 'processing')
    if (!hasActive) return
    const timer = window.setInterval(onRefresh, 3000)
    return () => window.clearInterval(timer)
  }, [documents, onRefresh])

  const failedDocs = documents.filter(
    (d) => d.status === 'failed' || d.failed_page_count > 0 || (d.failed_checkpoint_count || 0) > 0
  )

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault()
    const file = fileRef.current?.files?.[0]
    if (!file) {
      setMessage({ text: 'Please select a PDF file to upload.', type: 'err' })
      return
    }
    setUploading(true)
    setMessage(null)
    try {
      const res = await api.uploadDocument(file, {
        company_name: company.trim() || undefined,
        fiscal_year: fiscalYear.trim() || undefined,
      })
      setMessage({
        text: res.duplicate ? res.message : `Uploaded "${res.filename}" — status: ${res.status}`,
        type:
          res.status === 'failed'
            ? 'err'
            : res.status === 'completed_with_warnings'
            ? 'warn'
            : 'ok',
      })
      if (fileRef.current) fileRef.current.value = ''
      setCompany('')
      setFiscalYear('')
      onRefresh()
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : 'Upload failed.', type: 'err' })
    } finally {
      setUploading(false)
    }
  }

  const handleRetry = async (docId: string, pages?: number[]) => {
    try {
      await api.retryDocument(docId, pages)
      setMessage({ text: 'Retry triggered from failed checkpoints.', type: 'ok' })
      onRefresh()
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : 'Retry failed.', type: 'err' })
    }
  }

  const handleDelete = async (docId: string, name: string) => {
    if (!confirm(`Delete "${name}" and all extracted chunks/tables?`)) return
    try {
      await api.deleteDocument(docId)
      onRefresh()
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : 'Delete failed.', type: 'err' })
    }
  }

  return (
    <div className="max-w-[1440px] mx-auto px-4 sm:px-6 py-6 space-y-6">
      {/* Upload Card */}
      <form onSubmit={handleUpload} className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm">
        <div className="flex flex-col md:flex-row md:items-end gap-4">
          <div className="flex-1">
            <label className="block text-xs font-semibold text-slate-700 mb-1.5">Upload Multi-Modal PDF Document</label>
            <input
              ref={fileRef}
              type="file"
              accept=".pdf,application/pdf"
              className="block w-full text-xs text-slate-600 file:mr-3 file:py-2 file:px-3 file:rounded-lg file:border-0 file:text-xs file:font-semibold file:bg-brand-50 file:text-brand-700 hover:file:bg-brand-100 border border-slate-200 rounded-lg cursor-pointer"
            />
          </div>
          <div className="w-full md:w-48">
            <label className="block text-xs font-medium text-slate-600 mb-1.5">Company Name</label>
            <input
              type="text"
              value={company}
              onChange={(e) => setCompany(e.target.value)}
              placeholder="e.g. Apex Corp"
              className="w-full px-3 py-2 text-xs border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-brand-500"
            />
          </div>
          <div className="w-full md:w-28">
            <label className="block text-xs font-medium text-slate-600 mb-1.5">Fiscal Year</label>
            <input
              type="number"
              value={fiscalYear}
              onChange={(e) => setFiscalYear(e.target.value)}
              placeholder="2024"
              className="w-full px-3 py-2 text-xs border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-brand-500"
            />
          </div>
          <button
            type="submit"
            disabled={uploading}
            className="inline-flex items-center justify-center gap-2 px-4 py-2 rounded-lg bg-brand-600 hover:bg-brand-700 text-white text-xs font-semibold shadow-sm disabled:opacity-50"
          >
            <UploadCloud className="w-4 h-4" />
            {uploading ? 'Ingesting…' : 'Upload & Ingest'}
          </button>
        </div>
        {message && (
          <p
            className={`mt-3 text-xs ${
              message.type === 'ok'
                ? 'text-emerald-700'
                : message.type === 'warn'
                ? 'text-amber-700'
                : 'text-rose-600'
            }`}
          >
            {message.text}
          </p>
        )}
      </form>

      {failedDocs.length > 0 && (
        <div className="bg-rose-50 border border-rose-200 rounded-xl px-4 py-3 flex flex-wrap items-center justify-between gap-2 text-xs text-rose-800">
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-rose-600 shrink-0" />
            <span>
              <strong>{failedDocs.length}</strong> {failedDocs.length === 1 ? 'document has' : 'documents have'} failed pages or checkpoints that can be retried without re-running completed work.
            </span>
          </div>
        </div>
      )}

      {/* Documents Table */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="px-5 py-3.5 border-b border-slate-200 flex items-center justify-between">
          <h2 className="text-sm font-semibold text-slate-900">Document Library</h2>
          <button onClick={onRefresh} className="text-xs text-brand-600 hover:underline font-medium">
            Refresh
          </button>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse text-xs">
            <thead>
              <tr className="bg-slate-50 border-b border-slate-200 text-slate-500 uppercase tracking-wider text-[10px]">
                <th className="py-3 px-4">Document</th>
                <th className="py-3 px-3">Company / Year</th>
                <th className="py-3 px-3">Pages</th>
                <th className="py-3 px-3">Extracted</th>
                <th className="py-3 px-3">Status & Stage</th>
                <th className="py-3 px-3">Warnings</th>
                <th className="py-3 px-4 text-right">Actions</th>
              </tr>
            </thead>
            <tbody>
              {loading && documents.length === 0 && (
                <tr>
                  <td colSpan={7} className="py-12 text-center text-slate-500">
                    Loading documents from database… <span className="text-slate-400">(first load may take ~30s while the free-tier server wakes up)</span>
                  </td>
                </tr>
              )}
              {!loading && documents.length === 0 && (
                <tr>
                  <td colSpan={7} className="py-12 text-center text-slate-500">
                    No documents uploaded yet. Upload a PDF above to begin multi-modal ingestion.
                  </td>
                </tr>
              )}
              {documents.map((doc) => (
                <tr key={doc.id} className="border-b border-slate-100 hover:bg-slate-50/70">
                  <td className="py-3 px-4 font-medium text-slate-900 max-w-xs truncate">
                    {doc.original_filename}
                    <div className="text-[11px] text-slate-400 font-normal">
                      {(doc.file_size_bytes / 1024).toFixed(1)} KB
                      {doc.processing_duration_ms != null && ` • ${doc.processing_duration_ms}ms`}
                    </div>
                  </td>
                  <td className="py-3 px-3 text-slate-700">
                    {doc.company_name || '—'}
                    {doc.fiscal_year ? <span className="text-slate-400"> ({doc.fiscal_year})</span> : null}
                  </td>
                  <td className="py-3 px-3 tabular-nums">{doc.page_count}</td>
                  <td className="py-3 px-3 text-slate-600 tabular-nums">
                    {doc.table_count} tbl • {doc.figure_count} fig
                  </td>
                  <td className="py-3 px-3">
                    <div className="flex flex-col gap-1 items-start">
                      <StatusBadge status={doc.status} />
                      <span className="text-[10px] text-slate-500">{doc.current_stage || '—'} ({doc.progress_percent}%)</span>
                    </div>
                  </td>
                  <td className="py-3 px-3">
                    {doc.warnings.length > 0 || doc.failed_page_count > 0 || (doc.failed_checkpoint_count || 0) > 0 ? (
                      <span className="inline-flex items-center gap-1 text-amber-700 font-medium">
                        <AlertTriangle className="w-3.5 h-3.5" />
                        {doc.warnings.length} warn / {doc.failed_page_count} pg fail
                        {(doc.failed_checkpoint_count || 0) > 0 ? ` / ${doc.failed_checkpoint_count} stage fail` : ''}
                      </span>
                    ) : (
                      <span className="text-slate-400">None</span>
                    )}
                  </td>
                  <td className="py-3 px-4 text-right whitespace-nowrap space-x-1.5">
                    <button
                      onClick={() => setSelectedDocId(doc.id)}
                      className="inline-flex items-center gap-1 px-2 py-1 rounded border border-slate-200 hover:bg-slate-100 text-slate-700"
                      title="Inspect pages, tables & checkpoints"
                    >
                      <Eye className="w-3.5 h-3.5" /> Inspect
                    </button>
                    <button
                      onClick={() => onOpenInQA(doc.id)}
                      className="inline-flex items-center gap-1 px-2 py-1 rounded border border-brand-200 bg-brand-50 text-brand-700 hover:bg-brand-100"
                    >
                      Ask Q&A
                    </button>
                    {(doc.status === 'failed' || doc.failed_page_count > 0 || (doc.failed_checkpoint_count || 0) > 0) && (
                      <button
                        onClick={() => handleRetry(doc.id)}
                        className="inline-flex items-center gap-1 px-2 py-1 rounded border border-amber-200 bg-amber-50 text-amber-700 hover:bg-amber-100"
                      >
                        <RotateCcw className="w-3.5 h-3.5" /> Retry
                      </button>
                    )}
                    <button
                      onClick={() => handleDelete(doc.id, doc.original_filename)}
                      className="inline-flex items-center p-1 rounded text-slate-400 hover:text-rose-600 hover:bg-rose-50"
                      title="Delete document"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {selectedDocId && (
        <DocumentDetailModal
          documentId={selectedDocId}
          onClose={() => setSelectedDocId(null)}
          onRetry={(id, pages) => {
            handleRetry(id, pages)
            setSelectedDocId(null)
          }}
        />
      )}
    </div>
  )
}
