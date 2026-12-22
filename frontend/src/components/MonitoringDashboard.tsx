import React, { useEffect, useState } from 'react'
import { Activity, AlertTriangle, Clock, Cpu, Database, RefreshCw, Zap } from 'lucide-react'
import { api } from '../api/client'
import { MonitoringOverview } from '../types'
import { StatusBadge } from './StatusBadge'

function formatLocalTime(iso: string): string {
  if (!iso) return ''
  // SQLite returns UTC timestamps without a trailing 'Z'; treat naive ISO strings as UTC.
  const hasTz = /[zZ]|[+-]\d{2}:\d{2}$/.test(iso)
  const d = new Date(hasTz ? iso : `${iso}Z`)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleTimeString()
}

export const MonitoringDashboard: React.FC = () => {
  const [data, setData] = useState<MonitoringOverview | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null)

  const load = () => {
    setLoading(true)
    setError(null)
    api
      .getMonitoringOverview()
      .then((res) => {
        setData(res)
        setLastUpdated(new Date())
      })
      .catch((err) => {
        setError(err instanceof Error ? err.message : 'Failed to refresh monitoring metrics.')
      })
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    load()
  }, [])

  if (loading && !data) {
    return <div className="p-8 text-xs text-slate-500">Loading live monitoring metrics…</div>
  }
  if (!data) {
    return <div className="p-8 text-xs text-rose-600">Could not load monitoring overview. Ensure the backend is running.</div>
  }

  const cards = [
    { label: 'Documents', value: `${data.completed_documents} / ${data.total_documents}`, sub: `${data.failed_documents} failed`, icon: <Database className="w-4 h-4 text-brand-600" /> },
    { label: 'Pages Processed', value: data.total_pages_processed, sub: `${data.total_tables_extracted} tables • ${data.total_figures_extracted} figures`, icon: <Activity className="w-4 h-4 text-emerald-600" /> },
    { label: 'Avg Processing Time', value: `${data.avg_processing_duration_ms.toLocaleString()} ms`, sub: `${data.total_chunks} vector chunks`, icon: <Clock className="w-4 h-4 text-blue-600" /> },
    { label: 'Avg Query Latency', value: `${data.avg_query_latency_ms} ms`, sub: `${data.total_queries} total queries`, icon: <Zap className="w-4 h-4 text-amber-600" /> },
    { label: 'API Calls & Tokens', value: data.total_api_calls, sub: `${data.total_tokens_used.toLocaleString()} tokens used`, icon: <Cpu className="w-4 h-4 text-indigo-600" /> },
    { label: 'Failures & Retries', value: `${data.total_api_failures} / ${data.total_retries}`, sub: `${data.failure_rate_percent ?? 0}% API fail rate • ${data.failed_checkpoints_count} failed cp`, icon: <AlertTriangle className="w-4 h-4 text-rose-600" /> },
  ]

  return (
    <div className="max-w-[1440px] mx-auto px-4 sm:px-6 py-6 space-y-6">
      <div className="flex items-center justify-between gap-4">
        <div>
          <h2 className="text-base font-semibold text-slate-900">System Monitoring & API Usage</h2>
          <p className="text-xs text-slate-500">
            Live backend metrics • Rate limits: {data.current_rpm}/{data.rpm_limit} RPM • {data.current_tpm.toLocaleString()}/{data.tpm_limit.toLocaleString()} TPM
            {lastUpdated && ` • Updated ${lastUpdated.toLocaleTimeString()}`}
          </p>
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium bg-white border border-slate-300 rounded-lg hover:bg-slate-50 disabled:opacity-60 disabled:cursor-not-allowed shrink-0"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          {loading ? 'Refreshing…' : 'Refresh'}
        </button>
      </div>

      {error && (
        <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-700 flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-4">
        {cards.map((c) => (
          <div key={c.label} className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm">
            <div className="flex items-center justify-between mb-2">
              <span className="text-[11px] font-medium text-slate-500">{c.label}</span>
              {c.icon}
            </div>
            <div className="text-xl font-bold text-slate-900 tabular-nums">{c.value}</div>
            <div className="text-[11px] text-slate-500 mt-1">{c.sub}</div>
          </div>
        ))}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Recent Queries */}
        <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
          <div className="px-4 py-3 border-b border-slate-200 text-xs font-semibold text-slate-900">
            Recent Q&A Queries
          </div>
          <div className="overflow-y-auto max-h-80">
            <table className="w-full table-fixed text-left text-xs border-collapse">
              <thead className="sticky top-0 z-10">
                <tr className="bg-slate-50 border-b border-slate-200 text-slate-500 text-[10px] uppercase">
                  <th className="py-2 px-3 w-[40%]">Question</th>
                  <th className="py-2 px-2 w-[18%]">Type</th>
                  <th className="py-2 px-2 w-[13%]">Latency</th>
                  <th className="py-2 px-2 w-[12%]">Tokens</th>
                  <th className="py-2 px-2 w-[17%]">Status</th>
                </tr>
              </thead>
              <tbody>
                {data.recent_queries.length === 0 && (
                  <tr><td colSpan={5} className="py-6 text-center text-slate-400">No queries recorded yet.</td></tr>
                )}
                {data.recent_queries.map((q) => (
                  <tr key={q.id} className="border-b border-slate-100 hover:bg-slate-50/70">
                    <td className="py-2 px-3 truncate text-slate-800" title={q.question}>{q.question}</td>
                    <td className="py-2 px-2 capitalize text-slate-600 truncate">{q.question_type}</td>
                    <td className="py-2 px-2 tabular-nums whitespace-nowrap">{q.latency_ms}ms</td>
                    <td className="py-2 px-2 tabular-nums whitespace-nowrap">{q.total_tokens}</td>
                    <td className="py-2 px-2 whitespace-nowrap">
                      <StatusBadge status={q.insufficient_evidence ? 'warning' : q.verification_passed ? 'verified' : 'unverified'} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        {/* Recent Processing Logs */}
        <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
          <div className="px-4 py-3 border-b border-slate-200 text-xs font-semibold text-slate-900">
            Recent Processing Logs ({data.extraction_warnings_count} warnings)
          </div>
          <div className="overflow-y-auto max-h-80 divide-y divide-slate-100 text-xs">
            {data.recent_logs.length === 0 && (
              <div className="py-6 text-center text-slate-400">No processing logs yet.</div>
            )}
            {data.recent_logs.map((log) => (
              <div key={log.id} className="px-4 py-2.5 flex items-start gap-2">
                <span
                  className={`px-1.5 py-0.5 rounded text-[10px] font-semibold shrink-0 ${
                    log.level === 'ERROR'
                      ? 'bg-rose-100 text-rose-700'
                      : log.level === 'WARNING'
                      ? 'bg-amber-100 text-amber-700'
                      : 'bg-slate-100 text-slate-600'
                  }`}
                >
                  {log.level}
                </span>
                <div className="min-w-0">
                  <p className="text-slate-800 break-words">{log.message}</p>
                  <p className="text-[10px] text-slate-400">
                    {log.stage || 'pipeline'} {log.page_number ? `• p.${log.page_number}` : ''} • {formatLocalTime(log.created_at)}
                  </p>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
