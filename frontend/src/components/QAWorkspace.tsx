import React, { useState } from 'react'
import { AlertCircle, Calculator, CheckCircle2, FileText, Send, Sparkles } from 'lucide-react'
import { api } from '../api/client'
import { AskResponse, CitationItem, DocumentSummary } from '../types'
import { PdfEvidenceViewer } from './PdfEvidenceViewer'
import { StatusBadge } from './StatusBadge'

interface Props {
  documents: DocumentSummary[]
  initialDocumentId?: string | null
}

const DEFAULT_SAMPLE_QUESTIONS = [
  'What was the revenue for 2024?',
  'What were the research and development expenses in 2024?',
  'Compare year-over-year revenue growth from 2023 to 2024',
  'What are the main supply chain risks?',
  'Summarize cybersecurity risks',
  'What is the operating margin for 2024?',
  'What was the weather in Tokyo yesterday?',
]

const EDGAR_2010_SAMPLE_QUESTIONS = [
  'What is the business overview?',
  'What are the main risk factors?',
  'What was the market capitalization?',
  'What was the annual return and 252-day return?',
  'What is the CIK and SIC code?',
  'What was the revenue in 2024?',
  'What was the weather in Tokyo yesterday?',
]

const GENERIC_SAMPLE_QUESTIONS = [
  'Summarize the key details of this document',
  'What organization or person is mentioned?',
  'What dates or milestones appear in this document?',
  'What was the revenue in 2024?',
  'What was the weather in Tokyo yesterday?',
]

export const QAWorkspace: React.FC<Props> = ({ documents, initialDocumentId }) => {
  const [question, setQuestion] = useState('')
  const [filterDocId, setFilterDocId] = useState<string>(initialDocumentId || '')
  const [loading, setLoading] = useState(false)
  const [streamStage, setStreamStage] = useState<string>('')
  const [streamingText, setStreamingText] = useState<string>('')
  const [streamingCitations, setStreamingCitations] = useState<CitationItem[]>([])
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<AskResponse | null>(null)

  const [viewerDocId, setViewerDocId] = useState<string | null>(initialDocumentId || null)
  const [viewerDocName, setViewerDocName] = useState<string>('')
  const [viewerPage, setViewerPage] = useState<number>(1)
  const [activeCitation, setActiveCitation] = useState<CitationItem | null>(null)

  const selectedDoc = documents.find((d) => d.id === filterDocId)
  const isEdgarFiling = Boolean(
    selectedDoc &&
      (selectedDoc.document_type === 'SEC-10K' ||
        selectedDoc.original_filename.toUpperCase().startsWith('EDGAR_'))
  )
  const isSample2024Filing = Boolean(
    selectedDoc &&
      (selectedDoc.document_type === '10-K' ||
        selectedDoc.fiscal_year === 2024 ||
        /10[-_]?k.*2024|2024.*10[-_]?k/i.test(selectedDoc.original_filename))
  )
  const sampleQuestions = !selectedDoc
    ? DEFAULT_SAMPLE_QUESTIONS
    : isEdgarFiling
    ? EDGAR_2010_SAMPLE_QUESTIONS
    : isSample2024Filing
    ? DEFAULT_SAMPLE_QUESTIONS
    : GENERIC_SAMPLE_QUESTIONS

  const handleAsk = async (qOverride?: string) => {
    const q = (qOverride ?? question).trim()
    if (!q) return
    setLoading(true)
    setError(null)
    setResult(null)
    setStreamStage('Starting query...')
    setStreamingText('')
    setStreamingCitations([])
    try {
      const streamed = await api.askQuestionStream(q, filterDocId ? [filterDocId] : undefined, {
        onStatus: (_stage, msg) => setStreamStage(msg),
        onToken: (text) => setStreamingText((prev) => prev + text),
        onCitation: (cit) => setStreamingCitations((prev) => [...prev, cit]),
        onDone: (res) => {
          setResult(res)
          if (res.citations.length > 0) {
            selectCitation(res.citations[0])
          } else {
            setActiveCitation(null)
          }
        },
      })
      if (!streamed) {
        const res = await api.askQuestion(q, filterDocId ? [filterDocId] : undefined)
        setResult(res)
        if (res.citations.length > 0) selectCitation(res.citations[0])
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Question failed.'
      if (/failed to fetch|networkerror|incomplete/i.test(msg)) {
        try {
          setStreamStage('Retrying without streaming...')
          const fallbackRes = await api.askQuestion(q, filterDocId ? [filterDocId] : undefined)
          setResult(fallbackRes)
          if (fallbackRes.citations.length > 0) {
            selectCitation(fallbackRes.citations[0])
          } else {
            setActiveCitation(null)
          }
          return
        } catch (fallbackErr) {
          setError(fallbackErr instanceof Error ? fallbackErr.message : msg)
          return
        }
      }
      setError(msg)
    } finally {
      setLoading(false)
      setStreamStage('')
    }
  }

  const selectCitation = (cit: CitationItem) => {
    setActiveCitation(cit)
    setViewerDocId(cit.document_id)
    setViewerDocName(cit.document_name)
    setViewerPage(cit.page_number)
  }

  return (
    <div className="max-w-[1600px] mx-auto px-4 sm:px-6 py-4 h-[calc(100vh-56px)]">
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 h-full">
        {/* LEFT: Interactive PDF.js Evidence Viewer */}
        <div className="h-[520px] lg:h-full min-h-0">
          <PdfEvidenceViewer
            documentId={viewerDocId}
            documentName={viewerDocName || documents.find((d) => d.id === viewerDocId)?.original_filename}
            pageNumber={viewerPage}
            onPageChange={setViewerPage}
            activeCitation={activeCitation}
          />
        </div>

        {/* RIGHT: Q&A Interface */}
        <div className="flex flex-col h-full min-h-0 min-w-0 bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
          <div className="p-4 border-b border-slate-200 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-slate-900 flex items-center gap-1.5">
                <Sparkles className="w-4 h-4 text-brand-600" />
                Citation-Verified Q&A
              </h2>
              <select
                value={documents.some((d) => d.id === filterDocId) ? filterDocId : ''}
                onChange={(e) => {
                  const newId = e.target.value
                  setFilterDocId(newId)
                  setActiveCitation(null)
                  setResult(null)
                  setError(null)
                  if (newId) {
                    const chosen = documents.find((d) => d.id === newId)
                    setViewerDocId(newId)
                    setViewerDocName(chosen?.original_filename || '')
                    setViewerPage(1)
                  }
                }}
                className="text-xs border border-slate-300 rounded-md px-2 py-1 text-slate-700 max-w-[260px]"
              >
                <option value="">All uploaded documents</option>
                {documents.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.company_name ? `${d.company_name} — ` : ''}{d.original_filename}
                  </option>
                ))}
              </select>
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault()
                handleAsk()
              }}
              className="flex gap-2"
            >
              <input
                type="text"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder="Ask a factual, numerical, comparison, or risk question…"
                className="flex-1 px-3 py-2 text-xs border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-brand-500"
              />
              <button
                type="submit"
                disabled={loading}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-brand-600 hover:bg-brand-700 text-white text-xs font-semibold disabled:opacity-50"
              >
                <Send className="w-3.5 h-3.5" />
                {loading ? 'Verifying…' : 'Ask'}
              </button>
            </form>

            <div className="flex flex-wrap gap-1.5">
              {sampleQuestions.map((sq) => (
                <button
                  key={sq}
                  type="button"
                  onClick={() => {
                    setQuestion(sq)
                    handleAsk(sq)
                  }}
                  className="text-[11px] px-2 py-0.5 rounded-full bg-slate-100 hover:bg-brand-50 hover:text-brand-700 text-slate-600 transition-colors"
                >
                  {sq}
                </button>
              ))}
            </div>
          </div>

          <div className="flex-1 overflow-y-auto p-4 space-y-4">
            {error && (
              <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-700 flex items-start gap-2">
                <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                <span>{error}</span>
              </div>
            )}

            {loading && (
              <div className="space-y-3">
                <div className="flex items-center gap-2 text-xs text-brand-700 bg-brand-50 border border-brand-200 rounded-lg px-3 py-2">
                  <Sparkles className="w-3.5 h-3.5 animate-pulse shrink-0" />
                  <span>{streamStage || 'Verifying evidence...'}</span>
                </div>
                {streamingText && (
                  <div className="p-3.5 rounded-lg border border-slate-200 bg-slate-50 text-xs text-slate-800 leading-relaxed whitespace-pre-wrap">
                    {streamingText}
                    <span className="inline-block w-1.5 h-3.5 bg-brand-500 ml-0.5 animate-pulse align-middle" />
                  </div>
                )}
                {streamingCitations.length > 0 && (
                  <p className="text-[11px] text-slate-500">
                    Verified {streamingCitations.length} citation{streamingCitations.length === 1 ? '' : 's'}…
                  </p>
                )}
              </div>
            )}

            {!result && !loading && (
              <div className="h-full flex flex-col items-center justify-center text-slate-400 text-center py-12">
                <FileText className="w-9 h-9 mb-2 opacity-60" />
                <p className="text-xs max-w-sm">
                  Every factual claim and number is verified against extracted document evidence. Unsupported claims are rejected automatically.
                </p>
              </div>
            )}

            {result && (
              <div className="space-y-4">
                {/* Metadata Badges */}
                <div className="flex flex-wrap items-center gap-2 text-[11px]">
                  <span className="px-2 py-0.5 rounded bg-indigo-50 text-indigo-700 border border-indigo-200 font-medium capitalize">
                    Type: {result.question_type}
                  </span>
                  <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-700 border border-slate-200 font-medium uppercase">
                    Retrieval: {result.retrieval_strategy}
                  </span>
                  <span className="px-2 py-0.5 rounded bg-slate-50 text-slate-600 border border-slate-200 tabular-nums">
                    {result.latency_ms}ms • {result.total_tokens} tok
                  </span>
                  <StatusBadge
                    status={result.insufficient_evidence ? 'warning' : result.verification_passed ? 'verified' : 'unverified'}
                    label={result.insufficient_evidence ? 'Insufficient Evidence' : result.verification_passed ? 'Verified Answer' : 'Partial Verification'}
                  />
                </div>

                {/* Answer Card */}
                <div
                  className={`p-3.5 rounded-lg border text-xs leading-relaxed whitespace-pre-wrap ${
                    result.insufficient_evidence
                      ? 'bg-amber-50 border-amber-200 text-amber-900'
                      : 'bg-slate-50 border-slate-200 text-slate-800'
                  }`}
                >
                  {result.insufficient_evidence ? (
                    <div className="flex items-start gap-2">
                      <AlertCircle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
                      <span>{result.answer}</span>
                    </div>
                  ) : (
                    result.answer
                  )}
                </div>

                {/* Rejected claims transparency banner */}
                {Number(result.verification_summary?.rejected_claims || 0) > 0 && (
                  <div className="p-2.5 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-800">
                    <strong>{String(result.verification_summary.rejected_claims)}</strong> unsupported claim(s) were automatically rejected during citation verification.
                  </div>
                )}

                {/* Calculations Audit */}
                {result.calculations.length > 0 && (
                  <div className="space-y-2">
                    <h3 className="text-xs font-semibold text-slate-700 flex items-center gap-1.5">
                      <Calculator className="w-3.5 h-3.5 text-teal-600" />
                      Deterministic Calculations
                    </h3>
                    {result.calculations.map((calc, i) => (
                      <div key={i} className="p-2.5 rounded-lg bg-teal-50 border border-teal-200 text-xs text-teal-900 font-mono">
                        <div className="font-sans font-semibold">{String(calc.label || calc.type)}</div>
                        <div className="text-[11px] mt-0.5">{String(calc.method || '')}</div>
                      </div>
                    ))}
                  </div>
                )}

                {/* Claim-Level Citations */}
                {result.citations.length > 0 && (
                  <div className="space-y-2">
                    <h3 className="text-xs font-semibold text-slate-700">
                      Supporting Citations ({result.citations.length}) — Click to highlight in PDF
                    </h3>
                    <div className="space-y-2">
                      {result.citations.map((cit, i) => {
                        const isActive = activeCitation?.id === cit.id
                        return (
                          <button
                            key={cit.id}
                            onClick={() => selectCitation(cit)}
                            className={`w-full text-left p-3 rounded-lg border transition-all text-xs ${
                              isActive
                                ? 'border-amber-400 bg-amber-50/70 ring-1 ring-amber-300'
                                : 'border-slate-200 hover:border-brand-300 hover:bg-slate-50'
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2 mb-1">
                              <span className="font-semibold text-slate-800 flex items-center gap-1.5">
                                {cit.verified && <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600 shrink-0" />}
                                <span>[{i + 1}] {cit.document_name} • p.{cit.page_number}</span>
                              </span>
                              <div className="flex items-center gap-1">
                                <span className="px-1.5 py-0.5 rounded bg-slate-100 text-slate-600 text-[10px] uppercase font-medium">
                                  {cit.source_type}
                                </span>
                                <StatusBadge status={cit.verification_status} />
                              </div>
                            </div>
                            <p className="text-slate-700 italic border-l-2 border-slate-300 pl-2 my-1">
                              “{cit.evidence_text.slice(0, 220)}”
                            </p>
                            {cit.calculation_method && (
                              <p className="text-[11px] font-mono text-teal-700 mt-1">
                                Formula: {cit.calculation_method}
                              </p>
                            )}
                            <p className="text-[10px] text-slate-500 mt-1">{cit.verification_reason}</p>
                          </button>
                        )
                      })}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
