import React from 'react'
import { Activity, FileSearch, FileText } from 'lucide-react'

export type ActiveTab = 'library' | 'qa' | 'monitoring'

interface Props {
  activeTab: ActiveTab
  onTabChange: (tab: ActiveTab) => void
  documentCount: number
}

export const Navbar: React.FC<Props> = ({ activeTab, onTabChange, documentCount }) => {
  const navItems: { id: ActiveTab; label: string; icon: React.ReactNode }[] = [
    { id: 'library', label: `Documents (${documentCount})`, icon: <FileText className="w-4 h-4" /> },
    { id: 'qa', label: 'Citation Q&A', icon: <FileSearch className="w-4 h-4" /> },
    { id: 'monitoring', label: 'Monitoring', icon: <Activity className="w-4 h-4" /> },
  ]

  return (
    <header className="sticky top-0 z-30 bg-white border-b border-slate-200 shadow-sm">
      <div className="max-w-[1600px] mx-auto px-4 sm:px-6 h-14 flex items-center justify-between">
        <div className="flex items-center gap-2.5">
          <img
            src="/doculens-logo.svg"
            alt="App Logo"
            className="w-9 h-9 rounded-xl shadow-sm shrink-0"
          />
          <div>
            <h1 className="text-sm font-semibold text-slate-900 leading-tight">DocuVerify</h1>
            <p className="text-[11px] text-slate-500 leading-tight">Multi-Modal ETL & Citation-Verified Q&A</p>
          </div>
        </div>

        <nav className="flex items-center gap-1 bg-slate-100 p-1 rounded-lg">
          {navItems.map((item) => {
            const active = activeTab === item.id
            return (
              <button
                key={item.id}
                onClick={() => onTabChange(item.id)}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium transition-colors ${
                  active
                    ? 'bg-white text-brand-700 shadow-sm'
                    : 'text-slate-600 hover:text-slate-900 hover:bg-slate-200/50'
                }`}
              >
                {item.icon}
                <span>{item.label}</span>
              </button>
            )
          })}
        </nav>
      </div>
    </header>
  )
}
