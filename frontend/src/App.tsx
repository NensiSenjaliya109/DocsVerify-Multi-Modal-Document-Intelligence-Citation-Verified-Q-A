import React, { useCallback, useEffect, useState } from 'react'
import { api } from './api/client'
import { DocumentLibrary } from './components/DocumentLibrary'
import { MonitoringDashboard } from './components/MonitoringDashboard'
import { ActiveTab, Navbar } from './components/Navbar'
import { QAWorkspace } from './components/QAWorkspace'
import { DocumentSummary } from './types'

export default function App() {
  const [activeTab, setActiveTab] = useState<ActiveTab>('library')
  const [documents, setDocuments] = useState<DocumentSummary[]>([])
  const [loadingDocs, setLoadingDocs] = useState(true)
  const [qaDocId, setQaDocId] = useState<string | null>(null)
  const [apiError, setApiError] = useState<string | null>(null)

  const refreshDocuments = useCallback(() => {
    setLoadingDocs(true)
    api
      .listDocuments()
      .then((docs) => {
        setDocuments(docs)
        setApiError(null)
      })
      .catch((err) => {
        setApiError(
          err instanceof Error
            ? `Cannot reach backend API: ${err.message}`
            : 'Cannot reach backend API. Check VITE_API_BASE_URL and backend CORS settings.'
        )
      })
      .finally(() => setLoadingDocs(false))
  }, [])

  useEffect(() => {
    refreshDocuments()
  }, [refreshDocuments])

  const handleOpenInQA = (docId: string) => {
    setQaDocId(docId)
    setActiveTab('qa')
  }

  const handleTabChange = (tab: ActiveTab) => {
    setActiveTab(tab)
    if (tab === 'library' && documents.length === 0) {
      refreshDocuments()
    }
  }

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col">
      <Navbar activeTab={activeTab} onTabChange={handleTabChange} documentCount={documents.length} />
      {apiError && (
        <div className="bg-rose-50 border-b border-rose-200 px-4 sm:px-6 py-2.5 text-xs text-rose-800 flex items-center justify-between gap-4">
          <span>
            <strong>Connection Error:</strong> {apiError}
          </span>
          <button
            onClick={refreshDocuments}
            className="px-2.5 py-1 rounded bg-white border border-rose-300 text-rose-700 hover:bg-rose-100 font-medium shrink-0"
          >
            Retry
          </button>
        </div>
      )}
      <main className="flex-1">
        {activeTab === 'library' && (
          <DocumentLibrary
            documents={documents}
            loading={loadingDocs}
            onRefresh={refreshDocuments}
            onOpenInQA={handleOpenInQA}
          />
        )}
        {activeTab === 'qa' && (
          <QAWorkspace documents={documents} initialDocumentId={qaDocId} />
        )}
        {activeTab === 'monitoring' && <MonitoringDashboard />}
      </main>
    </div>
  )
}
