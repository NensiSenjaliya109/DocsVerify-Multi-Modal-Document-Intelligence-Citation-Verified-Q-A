import React, { useEffect, useRef, useState } from 'react'
import * as pdfjsLib from 'pdfjs-dist'
import { ChevronLeft, ChevronRight, FileText, ZoomIn, ZoomOut } from 'lucide-react'
import { api } from '../api/client'
import { CitationItem } from '../types'

// Configure PDF.js worker via Vite-friendly URL
pdfjsLib.GlobalWorkerOptions.workerSrc = new URL(
  'pdfjs-dist/build/pdf.worker.min.mjs',
  import.meta.url
).toString()

interface Props {
  documentId: string | null
  documentName?: string
  pageNumber: number
  onPageChange: (page: number) => void
  activeCitation: CitationItem | null
}

/**
 * Interactive PDF.js viewer with coordinate-converted bounding-box highlight overlays.
 *
 * Extraction coordinates (PyMuPDF & pdfplumber) use top-left origin in PDF points:
 *   bbox = [x0, y0, x1, y1]
 * PDF.js viewport maps PDF points directly using `scale` so converting to canvas px is:
 *   left = x0 * (viewport.width / sourcePageWidth)
 *   top  = y0 * (viewport.height / sourcePageHeight)
 */
export const PdfEvidenceViewer: React.FC<Props> = ({
  documentId,
  documentName,
  pageNumber,
  onPageChange,
  activeCitation,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const pdfDocRef = useRef<pdfjsLib.PDFDocumentProxy | null>(null)
  const [totalPages, setTotalPages] = useState(0)
  const [scale, setScale] = useState(0.92)
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [canvasDims, setCanvasDims] = useState<{ width: number; height: number; pdfW: number; pdfH: number } | null>(null)

  useEffect(() => {
    let cancelled = false
    if (!documentId) {
      pdfDocRef.current = null
      setTotalPages(0)
      setCanvasDims(null)
      return
    }
    setLoading(true)
    setError(null)
    setTotalPages(0)
    setCanvasDims(null)
    const url = api.getDocumentPdfUrl(documentId)
    const loadingTask = pdfjsLib.getDocument(url)
    loadingTask.promise
      .then((doc) => {
        if (cancelled) return
        pdfDocRef.current = doc
        setTotalPages(doc.numPages)
        // Auto-fit PDF width to viewport so left/right edges are never clipped
        doc.getPage(1).then((p) => {
          if (cancelled || !containerRef.current) return
          const unscaled = p.getViewport({ scale: 1 })
          const avail = Math.max(320, containerRef.current.clientWidth - 36)
          const fit = Math.max(0.65, Math.min(1.25, +(avail / unscaled.width).toFixed(2)))
          setScale(fit)
        }).catch(() => {})
        setLoading(false)
      })
      .catch((err) => {
        if (cancelled) return
        const msg = String(err?.message || 'unknown error')
        if (msg.toLowerCase().includes('missing pdf')) {
          setError(
            'This PDF could not be loaded (it may have been deleted or re-ingested with a new ID). Refresh the page and re-select the document.'
          )
        } else {
          setError(`Failed to load PDF: ${msg}`)
        }
        setLoading(false)
      })
    return () => {
      cancelled = true
      loadingTask.destroy().catch(() => {})
    }
  }, [documentId])

  useEffect(() => {
    const doc = pdfDocRef.current
    const canvas = canvasRef.current
    if (!doc || !canvas || totalPages === 0) return
    const safePage = Math.max(1, Math.min(pageNumber, totalPages))
    let cancelled = false

    doc.getPage(safePage).then((page) => {
      if (cancelled) return
      const unscaled = page.getViewport({ scale: 1 })
      const viewport = page.getViewport({ scale })
      const ctx = canvas.getContext('2d')
      if (!ctx) return
      canvas.width = viewport.width
      canvas.height = viewport.height
      setCanvasDims({
        width: viewport.width,
        height: viewport.height,
        pdfW: unscaled.width,
        pdfH: unscaled.height,
      })
      page.render({ canvasContext: ctx, viewport }).promise.catch(() => {})
    })
    return () => {
      cancelled = true
    }
  }, [documentId, pageNumber, scale, totalPages])

  const getOverlayStyle = (): React.CSSProperties | null => {
    if (
      !activeCitation ||
      !activeCitation.bbox ||
      activeCitation.bbox.length !== 4 ||
      activeCitation.page_number !== pageNumber ||
      activeCitation.document_id !== documentId ||
      !canvasDims
    ) {
      return null
    }
    const [x0, y0, x1, y1] = activeCitation.bbox
    const srcW = activeCitation.page_width || canvasDims.pdfW
    const srcH = activeCitation.page_height || canvasDims.pdfH
    const sx = canvasDims.width / srcW
    const sy = canvasDims.height / srcH
    const pad = 3
    return {
      left: Math.max(0, x0 * sx - pad),
      top: Math.max(0, y0 * sy - pad),
      width: Math.max(16, (x1 - x0) * sx + pad * 2),
      height: Math.max(12, (y1 - y0) * sy + pad * 2),
    }
  }

  const overlayStyle = getOverlayStyle()

  if (!documentId) {
    return (
      <div className="h-full flex flex-col items-center justify-center bg-slate-100 rounded-xl border border-dashed border-slate-300 text-slate-500 p-8 text-center">
        <FileText className="w-10 h-10 mb-3 text-slate-400" />
        <p className="text-sm font-medium text-slate-700">No PDF Selected</p>
        <p className="text-xs mt-1 max-w-xs">
          Ask a question on the right and click any citation to open the source document, jump to the cited page, and highlight its bounding box.
        </p>
      </div>
    )
  }

  return (
    <div className="flex flex-col h-full bg-slate-800 rounded-xl overflow-hidden shadow-sm border border-slate-700">
      {/* Toolbar */}
      <div className="flex items-center justify-between px-3 py-2 bg-slate-900 text-slate-100 text-xs border-b border-slate-700">
        <div className="flex items-center gap-2 min-w-0">
          <FileText className="w-4 h-4 text-brand-400 shrink-0" />
          <span className="truncate font-medium">{documentName || 'Document'}</span>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <div className="flex items-center bg-slate-800 rounded px-1">
            <button
              onClick={() => onPageChange(Math.max(1, pageNumber - 1))}
              disabled={pageNumber <= 1}
              className="p-1 hover:text-white disabled:opacity-40"
              title="Previous page"
            >
              <ChevronLeft className="w-3.5 h-3.5" />
            </button>
            <span className="px-2 tabular-nums">
              {pageNumber} / {totalPages || '?'}
            </span>
            <button
              onClick={() => onPageChange(Math.min(totalPages || 1, pageNumber + 1))}
              disabled={pageNumber >= totalPages}
              className="p-1 hover:text-white disabled:opacity-40"
              title="Next page"
            >
              <ChevronRight className="w-3.5 h-3.5" />
            </button>
          </div>
          <div className="flex items-center bg-slate-800 rounded px-1">
            <button onClick={() => setScale((s) => Math.max(0.6, +(s - 0.15).toFixed(2)))} className="p-1 hover:text-white" title="Zoom out">
              <ZoomOut className="w-3.5 h-3.5" />
            </button>
            <span className="px-1 tabular-nums">{Math.round(scale * 100)}%</span>
            <button onClick={() => setScale((s) => Math.min(2.2, +(s + 0.15).toFixed(2)))} className="p-1 hover:text-white" title="Zoom in">
              <ZoomIn className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </div>

      {/* Canvas Viewport — uses mx-auto (not justify-center) so horizontal overflow never clips left edge */}
      <div ref={containerRef} className="flex-1 overflow-auto p-4 bg-slate-700/70">
        {loading && <div className="text-slate-200 text-xs mt-12 text-center">Rendering PDF document…</div>}
        {error && <div className="text-rose-300 bg-rose-950/60 border border-rose-800 rounded-lg px-4 py-3 text-xs mt-6 mx-auto max-w-md">{error}</div>}
        {!loading && !error && (
          <div className="relative shadow-2xl bg-white w-fit mx-auto">
            <canvas ref={canvasRef} className="block" />
            {overlayStyle && (
              <div
                style={overlayStyle}
                className="absolute border-2 border-amber-500 bg-amber-300/30 rounded-sm pointer-events-none transition-all duration-200 ring-2 ring-amber-400/50"
                title={`Cited ${activeCitation?.source_type}: ${activeCitation?.evidence_text.slice(0, 100)}`}
              >
                <span className="absolute -top-4 left-0 bg-amber-500/95 text-slate-950 text-[9px] font-bold px-1.5 py-px rounded shadow whitespace-nowrap">
                  {activeCitation?.source_type.toUpperCase()}
                </span>
              </div>
            )}
          </div>
        )}
      </div>

      {activeCitation && activeCitation.document_id === documentId && (
        <div className="px-3 py-2 bg-slate-900/95 border-t border-slate-700 text-[11px] text-slate-300 flex items-center justify-between gap-2">
          <span className="truncate">
            <strong className="text-amber-400">Evidence (p.{activeCitation.page_number}):</strong>{' '}
            {activeCitation.evidence_text.slice(0, 140)}
          </span>
          <span className="shrink-0 text-slate-400 uppercase">{activeCitation.source_type}</span>
        </div>
      )}
    </div>
  )
}
