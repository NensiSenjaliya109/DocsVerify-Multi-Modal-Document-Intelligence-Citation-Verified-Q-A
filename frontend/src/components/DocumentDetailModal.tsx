import React, { useEffect, useState } from 'react'
import { AlertTriangle, Image as ImageIcon, RotateCcw, Table2, Tags, X } from 'lucide-react'
import { api } from '../api/client'
import { DocumentDetail } from '../types'
import { StatusBadge } from './StatusBadge'

interface Props {
  documentId: string
  onClose: () => void
  onRetry: (docId: string, pages?: number[]) => void
}

export const DocumentDetailModal: React.FC<Props> = ({ documentId, onClose, onRetry }) => {
  const [detail, setDetail] = useState<DocumentDetail | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [tab, setTab] = useState<'pages' | 'tables' | 'figures' | 'entities' | 'checkpoints' | 'warnings'>('pages')

  useEffect(() => {
    setError(null)
    api
      .getDocument(documentId)
      .then(setDetail)
      .catch((err) => setError(err instanceof Error ? err.message : 'Failed to load document details.'))
  }, [documentId])

  if (error) {
    return (
      <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
        <div className="bg-white rounded-xl p-6 max-w-md w-full space-y-3 text-xs">
          <p className="text-rose-600 font-medium">{error}</p>
          <button onClick={onClose} className="px-3 py-1.5 rounded bg-slate-100 hover:bg-slate-200 text-slate-700 font-medium">
            Close
          </button>
        </div>
      </div>
    )
  }

  if (!detail) {
    return (
      <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
        <div className="bg-white rounded-xl p-6 text-sm text-slate-600">Loading document details…</div>
      </div>
    )
  }

  return (
    <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
      <div className="bg-white rounded-xl shadow-2xl border border-slate-200 w-full max-w-4xl max-h-[88vh] flex flex-col overflow-hidden">
        <div className="flex items-start justify-between p-4 border-b border-slate-200">
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-base font-semibold text-slate-900">{detail.original_filename}</h2>
              <StatusBadge status={detail.status} />
            </div>
            <p className="text-xs text-slate-500 mt-0.5">
              {detail.company_name || 'Unknown Company'} • {detail.page_count} {detail.page_count === 1 ? 'page' : 'pages'} • {detail.table_count} {detail.table_count === 1 ? 'table' : 'tables'} • {detail.figure_count} {detail.figure_count === 1 ? 'figure' : 'figures'} • {detail.total_tokens_used.toLocaleString()} tokens
            </p>
          </div>
          <button onClick={onClose} className="p-1 text-slate-400 hover:text-slate-700 rounded">
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Sub-tabs */}
        <div className="flex gap-4 px-4 pt-2 border-b border-slate-200 text-xs font-medium">
          {[
            { id: 'pages', label: `Pages (${detail.pages.length})` },
            { id: 'tables', label: `Tables (${detail.tables.length})` },
            { id: 'figures', label: `Figures (${detail.figures.length})` },
            { id: 'entities', label: 'Entities' },
            { id: 'checkpoints', label: `Checkpoints (${detail.checkpoints.length})` },
            { id: 'warnings', label: `Warnings (${detail.warnings.length})` },
          ].map((t) => (
            <button
              key={t.id}
              onClick={() => setTab(t.id as typeof tab)}
              className={`pb-2.5 border-b-2 transition-colors ${
                tab === t.id ? 'border-brand-600 text-brand-700' : 'border-transparent text-slate-500 hover:text-slate-800'
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>

        <div className="flex-1 overflow-auto p-4 text-xs">
          {tab === 'pages' && (
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-slate-200 text-slate-500">
                  <th className="py-2 pr-3">Page</th>
                  <th className="py-2 pr-3">Method</th>
                  <th className="py-2 pr-3">Chars</th>
                  <th className="py-2 pr-3">Conf</th>
                  <th className="py-2 pr-3">Scanned</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2">Action</th>
                </tr>
              </thead>
              <tbody>
                {detail.pages.map((p) => (
                  <tr key={p.id} className="border-b border-slate-100 hover:bg-slate-50">
                    <td className="py-2 pr-3 font-medium">p.{p.page_number}</td>
                    <td className="py-2 pr-3 font-mono text-[11px]">{p.extraction_method}</td>
                    <td className="py-2 pr-3 tabular-nums">{p.char_count.toLocaleString()}</td>
                    <td className="py-2 pr-3 tabular-nums">{p.confidence_score != null ? `${Math.round(p.confidence_score * 100)}%` : '—'}</td>
                    <td className="py-2 pr-3">{p.is_scanned ? 'Yes (OCR)' : 'No'}</td>
                    <td className="py-2 pr-3"><StatusBadge status={p.status} /></td>
                    <td className="py-2">
                      {(p.status === 'failed' || p.needs_review) && (
                        <button
                          onClick={() => onRetry(detail.id, [p.page_number])}
                          className="inline-flex items-center gap-1 text-brand-600 hover:underline font-medium"
                        >
                          <RotateCcw className="w-3 h-3" /> Retry
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          {tab === 'tables' && (
            <div className="space-y-4">
              {detail.tables.length === 0 && <p className="text-slate-500">No tables extracted from this document.</p>}
              {detail.tables.map((t) => (
                <div key={t.id} className="border border-slate-200 rounded-lg overflow-hidden">
                  <div className="px-3 py-2 bg-slate-50 border-b border-slate-200 flex items-center justify-between">
                    <div className="flex items-center gap-2 font-medium text-slate-800">
                      <Table2 className="w-3.5 h-3.5 text-brand-600" />
                      <span>{t.title || `Table ${t.table_index + 1}`} (p.{t.page_number})</span>
                      {t.is_continuation && <span className="px-1.5 py-0.5 text-[10px] rounded bg-indigo-50 text-indigo-700 border border-indigo-200">Continuation</span>}
                      {t.continuation_uncertain && <span className="px-1.5 py-0.5 text-[10px] rounded bg-amber-50 text-amber-700 border border-amber-200">Uncertain Join</span>}
                    </div>
                    <span className="text-slate-500">{t.row_count}×{t.col_count} • {t.extraction_method}</span>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-left border-collapse">
                      <thead>
                        <tr className="bg-slate-100/70">
                          {t.headers.map((h, i) => (
                            <th key={i} className="px-2.5 py-1.5 border-b border-slate-200 font-semibold text-slate-700 whitespace-nowrap">{h || `Col ${i + 1}`}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {t.raw_json.slice(1, 10).map((row, ri) => (
                          <tr key={ri} className="border-b border-slate-100">
                            {row.map((cell, ci) => (
                              <td key={ci} className="px-2.5 py-1 text-slate-700 whitespace-nowrap">{cell}</td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ))}
            </div>
          )}

          {tab === 'figures' && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {detail.figures.length === 0 && (
                <p className="text-slate-500 col-span-2">No figures or charts extracted from this document.</p>
              )}
              {detail.figures.map((fig) => (
                <div key={fig.id} className="border border-slate-200 rounded-lg overflow-hidden bg-white">
                  <div className="px-3 py-2 bg-slate-50 border-b border-slate-200 flex items-center justify-between gap-2">
                    <span className="font-medium text-slate-800 flex items-center gap-1.5">
                      <ImageIcon className="w-3.5 h-3.5 text-brand-600" />
                      {fig.reference_label || `Figure ${fig.figure_index + 1}`} (p.{fig.page_number})
                    </span>
                    <span className="text-[10px] uppercase text-slate-500">{fig.figure_type}</span>
                  </div>
                  {fig.image_path && (
                    <div className="bg-slate-50 p-2 flex items-center justify-center border-b border-slate-100">
                      <img
                        src={api.getFigureImageUrl(detail.id, fig.id)}
                        alt={fig.caption || fig.reference_label || 'Extracted figure'}
                        className="max-h-56 object-contain rounded"
                      />
                    </div>
                  )}
                  <div className="p-3 space-y-1">
                    <p className="text-slate-700">{fig.caption || 'No caption detected near embedded figure.'}</p>
                    <p className="text-[10px] text-slate-400">
                      {fig.width && fig.height ? `${fig.width}×${fig.height}px • ` : ''}{fig.extraction_method}
                    </p>
                  </div>
                </div>
              ))}
            </div>
          )}

          {tab === 'entities' && (
            <div className="space-y-4">
              <div className="flex items-center gap-2 text-slate-700 font-semibold">
                <Tags className="w-4 h-4 text-brand-600" />
                Extracted Entities & Financial Metrics
              </div>
              {Object.entries(detail.entities || {}).map(([group, values]) => (
                <div key={group} className="border border-slate-200 rounded-lg p-3">
                  <div className="text-[11px] uppercase tracking-wider text-slate-500 font-semibold mb-2">
                    {group.replace(/_/g, ' ')} ({values.length})
                  </div>
                  {values.length === 0 ? (
                    <p className="text-slate-400">None detected</p>
                  ) : (
                    <div className="flex flex-wrap gap-1.5">
                      {values.map((val) => (
                        <span
                          key={val}
                          className="px-2 py-0.5 rounded-full bg-brand-50 text-brand-700 border border-brand-200 text-[11px] font-medium"
                        >
                          {val}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}

          {tab === 'checkpoints' && (
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-slate-200 text-slate-500">
                  <th className="py-2 pr-3">Page</th>
                  <th className="py-2 pr-3">Stage</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Retries</th>
                  <th className="py-2 pr-3">Duration</th>
                  <th className="py-2">Error</th>
                </tr>
              </thead>
              <tbody>
                {detail.checkpoints.map((cp) => (
                  <tr key={cp.id} className="border-b border-slate-100">
                    <td className="py-1.5 pr-3">{cp.page_number === 0 ? 'Doc' : `p.${cp.page_number}`}</td>
                    <td className="py-1.5 pr-3 font-mono text-[11px]">{cp.stage}</td>
                    <td className="py-1.5 pr-3"><StatusBadge status={cp.status} /></td>
                    <td className="py-1.5 pr-3">{cp.retry_count}/{cp.max_retries}</td>
                    <td className="py-1.5 pr-3 tabular-nums">{cp.duration_ms != null ? `${cp.duration_ms}ms` : '—'}</td>
                    <td className="py-1.5 text-rose-600 truncate max-w-xs">{cp.error_message || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          {tab === 'warnings' && (
            <div className="space-y-2">
              {detail.warnings.length === 0 && <p className="text-emerald-700">No extraction warnings recorded.</p>}
              {detail.warnings.map((w, i) => (
                <div key={i} className="flex items-start gap-2 p-2.5 rounded-lg bg-amber-50 border border-amber-200 text-amber-900">
                  <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5 text-amber-600" />
                  <span>{w}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
