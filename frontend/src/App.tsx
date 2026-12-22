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
  const [qaDocId, setQaDocId] = useState<string | null>(null)

  const refreshDocuments = useCallback(() => {
    api.listDocuments().then(setDocuments).catch(() => {})
  }, [])

  useEffect(() => {
    refreshDocuments()
  }, [refreshDocuments])

  const handleOpenInQA = (docId: string) => {
    setQaDocId(docId)
    setActiveTab('qa')
  }

  const handleTabChange = (tab: ActiveTab) => {
    refreshDocuments()
    setActiveTab(tab)
  }

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col">
      <Navbar activeTab={activeTab} onTabChange={handleTabChange} documentCount={documents.length} />
      <main className="flex-1">
        {activeTab === 'library' && (
          <DocumentLibrary
            documents={documents}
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
