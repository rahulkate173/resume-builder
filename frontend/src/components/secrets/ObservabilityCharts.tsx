import { useMemo, useState } from 'react'
import {
  Activity,
  AlertOctagon,
  BarChart3,
  CheckCircle2,
  Clock,
  Cpu,
  KeyRound,
  RefreshCw,
  ShieldAlert,
  TrendingUp,
} from 'lucide-react'
import type { ObservabilityData, ObservabilityTimelinePoint } from '@/api/client'

interface ObservabilityChartsProps {
  data: ObservabilityData | null
  scope: 'all' | 'current'
  onScopeChange: (scope: 'all' | 'current') => void
  onRefresh: () => void
  loading: boolean
}

function formatNumber(n: number) {
  return n.toLocaleString('en-US')
}

function formatTimestamp(ts: string | null) {
  if (!ts) return '—'
  const d = new Date(ts.endsWith('Z') ? ts : `${ts}Z`)
  if (Number.isNaN(d.getTime())) return ts
  return d.toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function StatusBadge({ status }: { status: 'active' | 'blocked' | 'not_configured' | 'replaced' | 'server_env' }) {
  if (status === 'active') {
    return <span className="badge badge-score-high">Active</span>
  }
  if (status === 'blocked') {
    return <span className="badge badge-score-low">Blocked / Quota Over</span>
  }
  if (status === 'replaced') {
    return <span className="badge bg-zinc-500/10 text-zinc-400 border border-zinc-500/20">Replaced</span>
  }
  if (status === 'server_env') {
    return <span className="badge badge-score-mid">Server Env</span>
  }
  return <span className="badge bg-zinc-500/10 text-zinc-400 border border-zinc-500/20">Not Configured</span>
}

export default function ObservabilityCharts({
  data,
  scope,
  onScopeChange,
  onRefresh,
  loading,
}: ObservabilityChartsProps) {
  const [chartMode, setChartMode] = useState<'cumulative' | 'per_request'>('cumulative')
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null)

  const summary = data?.summary
  const timeline = data?.timeline ?? []
  const byAgent = data?.by_agent ?? []
  const keyHistory = data?.key_history ?? []

  const chartStats = useMemo(() => {
    const limit = summary?.free_tier_token_limit || 250_000
    const maxCumulative = timeline.reduce((max, pt) => Math.max(max, pt.cumulative_tokens), 0)
    const maxPerReq = timeline.reduce((max, pt) => Math.max(max, pt.total_tokens), 0)
    const yMaxCumulative = Math.max(limit, maxCumulative, 1000) * 1.12
    const yMaxPerReq = Math.max(maxPerReq, 500) * 1.15
    return {
      limit,
      yMax: chartMode === 'cumulative' ? yMaxCumulative : yMaxPerReq,
    }
  }, [summary?.free_tier_token_limit, timeline, chartMode])

  const hoveredPoint: ObservabilityTimelinePoint | null =
    hoveredIdx !== null && timeline[hoveredIdx] ? timeline[hoveredIdx] : null

  const chartWidth = 720
  const chartHeight = 240
  const padLeft = 56
  const padRight = 20
  const padTop = 20
  const padBottom = 34
  const plotW = chartWidth - padLeft - padRight
  const plotH = chartHeight - padTop - padBottom

  const xForIndex = (idx: number) => {
    if (timeline.length <= 1) return padLeft + plotW / 2
    return padLeft + (idx / (timeline.length - 1)) * plotW
  }

  const yForValue = (val: number) => {
    const ratio = Math.min(1, Math.max(0, val / chartStats.yMax))
    return padTop + plotH - ratio * plotH
  }

  const linePath = useMemo(() => {
    if (timeline.length === 0) return ''
    return timeline
      .map((pt, i) => `${i === 0 ? 'M' : 'L'} ${xForIndex(i).toFixed(1)} ${yForValue(pt.cumulative_tokens).toFixed(1)}`)
      .join(' ')
  }, [timeline, chartStats.yMax])

  const areaPath = useMemo(() => {
    if (timeline.length === 0) return ''
    const firstX = xForIndex(0).toFixed(1)
    const lastX = xForIndex(timeline.length - 1).toFixed(1)
    const baseY = (padTop + plotH).toFixed(1)
    return `${linePath} L ${lastX} ${baseY} L ${firstX} ${baseY} Z`
  }, [linePath, timeline.length])

  const limitLineY = yForValue(chartStats.limit)
  const successRate = summary && summary.total_requests > 0
    ? Math.round((summary.successful_requests / summary.total_requests) * 100)
    : 100

  const maxAgentTokens = byAgent.reduce((m, item) => Math.max(m, item.total_tokens), 1)

  return (
    <section className="space-y-5 mt-6" aria-label="Gemini API observability">
      {/* Header & Controls */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <span className="dashboard-kicker">OBSERVABILITY & QUOTA</span>
          <h2 className="text-lg font-bold text-white mt-1">Token Consumption & Block Timeline</h2>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg border border-[#27272A] p-0.5 bg-[#09090B]">
            <button
              type="button"
              onClick={() => onScopeChange('all')}
              className={`px-2.5 py-1 rounded-md text-xs font-medium transition-colors ${
                scope === 'all' ? 'bg-zinc-800 text-white' : 'text-zinc-400 hover:text-white'
              }`}
            >
              All Keys
            </button>
            <button
              type="button"
              onClick={() => onScopeChange('current')}
              className={`px-2.5 py-1 rounded-md text-xs font-medium transition-colors ${
                scope === 'current' ? 'bg-zinc-800 text-white' : 'text-zinc-400 hover:text-white'
              }`}
            >
              Current Key
            </button>
          </div>
          <button
            type="button"
            onClick={onRefresh}
            disabled={loading}
            className="btn-secondary text-xs py-1.5 px-3"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </div>
      </div>

      {/* KPI Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <div className="card p-4">
          <div className="flex items-center justify-between text-xs text-zinc-500">
            <span>Active Key Tokens</span>
            <Cpu className="w-4 h-4 text-zinc-500" />
          </div>
          <div className="mt-2 text-2xl font-bold font-numeric text-white">
            {formatNumber(summary?.current_key_tokens ?? 0)}
          </div>
          <div className="mt-2">
            <div className="flex justify-between text-[11px] text-zinc-500 mb-1">
              <span>Free-tier budget</span>
              <span className="font-mono">{summary?.quota_used_percent ?? 0}%</span>
            </div>
            <div className="w-full h-1.5 rounded-full bg-zinc-800 overflow-hidden">
              <div
                className={`h-full rounded-full transition-all duration-500 ${
                  (summary?.quota_used_percent ?? 0) >= 90 || summary?.key_status === 'blocked'
                    ? 'bg-red-500'
                    : (summary?.quota_used_percent ?? 0) >= 70
                      ? 'bg-amber-400'
                      : 'bg-emerald-400'
                }`}
                style={{ width: `${Math.min(100, summary?.quota_used_percent ?? 0)}%` }}
              />
            </div>
          </div>
        </div>

        <div className="card p-4">
          <div className="flex items-center justify-between text-xs text-zinc-500">
            <span>Total Tokens ({scope === 'all' ? 'All' : 'Key'})</span>
            <TrendingUp className="w-4 h-4 text-zinc-500" />
          </div>
          <div className="mt-2 text-2xl font-bold font-numeric text-white">
            {formatNumber(summary?.total_tokens ?? 0)}
          </div>
          <p className="mt-2 text-[11px] text-zinc-500 font-mono">
            {formatNumber(summary?.prompt_tokens ?? 0)} in · {formatNumber(summary?.completion_tokens ?? 0)} out
          </p>
        </div>

        <div className="card p-4">
          <div className="flex items-center justify-between text-xs text-zinc-500">
            <span>API Calls</span>
            <Activity className="w-4 h-4 text-zinc-500" />
          </div>
          <div className="mt-2 text-2xl font-bold font-numeric text-white">
            {formatNumber(summary?.total_requests ?? 0)}
          </div>
          <p className="mt-2 text-[11px] text-zinc-500">
            {successRate}% success ({summary?.successful_requests ?? 0} ok)
          </p>
        </div>

        <div className="card p-4">
          <div className="flex items-center justify-between text-xs text-zinc-500">
            <span>Blocked / Quota Over</span>
            <ShieldAlert className="w-4 h-4 text-zinc-500" />
          </div>
          <div className="mt-2 flex items-center gap-2">
            <span className={`text-2xl font-bold font-numeric ${
              (summary?.blocked_events_count ?? 0) > 0 || summary?.key_status === 'blocked'
                ? 'text-red-400'
                : 'text-emerald-400'
            }`}>
              {summary?.blocked_events_count ?? 0}
            </span>
            {summary && <StatusBadge status={summary.key_status} />}
          </div>
          <p className="mt-2 text-[11px] text-zinc-500 truncate">
            {summary?.blocked_at
              ? `Blocked ${formatTimestamp(summary.blocked_at)}`
              : 'No quota blocks recorded'}
          </p>
        </div>
      </div>

      {/* Main Chart Card */}
      <div className="card p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
          <div>
            <h3 className="text-sm font-semibold text-white">
              {chartMode === 'cumulative'
                ? 'Cumulative Token Usage & Free-Tier Limit'
                : 'Tokens Consumed & Blocked Events per Request'}
            </h3>
            <p className="text-xs text-zinc-500 mt-0.5">
              Hover any point or bar to inspect token counts, active key, and exact block reason.
            </p>
          </div>
          <div className="inline-flex rounded-lg border border-[#27272A] p-0.5 bg-[#09090B]">
            <button
              type="button"
              onClick={() => setChartMode('cumulative')}
              className={`px-2.5 py-1 rounded-md text-xs font-medium transition-colors ${
                chartMode === 'cumulative' ? 'bg-zinc-800 text-white' : 'text-zinc-500 hover:text-white'
              }`}
            >
              Cumulative
            </button>
            <button
              type="button"
              onClick={() => setChartMode('per_request')}
              className={`px-2.5 py-1 rounded-md text-xs font-medium transition-colors ${
                chartMode === 'per_request' ? 'bg-zinc-800 text-white' : 'text-zinc-500 hover:text-white'
              }`}
            >
              Per Request
            </button>
          </div>
        </div>

        {timeline.length === 0 ? (
          <div className="h-56 flex flex-col items-center justify-center border border-dashed border-[#27272A] rounded-xl text-center p-6">
            <BarChart3 className="w-8 h-8 text-zinc-600 mb-2" />
            <p className="text-sm font-medium text-zinc-300">No Gemini API calls recorded yet</p>
            <p className="text-xs text-zinc-500 mt-1 max-w-md">
              Save your Gemini API key above and run any AI feature (Create with JD, Upload Resume, Rewrite Bullet, or ATS Audit) to see live token consumption and block events here.
            </p>
          </div>
        ) : (
          <div className="relative">
            <svg
              viewBox={`0 0 ${chartWidth} ${chartHeight}`}
              className="w-full h-60 overflow-visible select-none"
              role="img"
              aria-label="Gemini token consumption and block timeline chart"
            >
              <defs>
                <linearGradient id="tokenAreaGrad" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#10b981" stopOpacity="0.32" />
                  <stop offset="100%" stopColor="#10b981" stopOpacity="0.02" />
                </linearGradient>
              </defs>

              {/* Horizontal grid lines */}
              {[0, 0.25, 0.5, 0.75, 1].map((fraction) => {
                const y = padTop + plotH - fraction * plotH
                const val = Math.round(chartStats.yMax * fraction)
                return (
                  <g key={fraction}>
                    <line
                      x1={padLeft}
                      y1={y}
                      x2={chartWidth - padRight}
                      y2={y}
                      stroke="currentColor"
                      className="text-zinc-800"
                      strokeDasharray={fraction === 0 ? undefined : '3 3'}
                    />
                    <text
                      x={padLeft - 8}
                      y={y + 3}
                      textAnchor="end"
                      className="fill-zinc-500 text-[10px] font-mono"
                    >
                      {val >= 1000 ? `${(val / 1000).toFixed(val >= 10000 ? 0 : 1)}k` : val}
                    </text>
                  </g>
                )
              })}

              {/* Free-tier limit threshold line in cumulative mode */}
              {chartMode === 'cumulative' && (
                <g>
                  <line
                    x1={padLeft}
                    y1={limitLineY}
                    x2={chartWidth - padRight}
                    y2={limitLineY}
                    stroke="#f59e0b"
                    strokeWidth="1.5"
                    strokeDasharray="6 4"
                  />
                  <text
                    x={chartWidth - padRight}
                    y={Math.max(padTop + 10, limitLineY - 5)}
                    textAnchor="end"
                    className="fill-amber-400 text-[10px] font-mono"
                  >
                    Free Limit ({formatNumber(chartStats.limit)})
                  </text>
                </g>
              )}

              {/* Cumulative mode: area + line + points */}
              {chartMode === 'cumulative' && (
                <>
                  <path d={areaPath} fill="url(#tokenAreaGrad)" />
                  <path
                    d={linePath}
                    fill="none"
                    stroke="#10b981"
                    strokeWidth="2.2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                  {timeline.map((pt, i) => {
                    const cx = xForIndex(i)
                    const cy = yForValue(pt.cumulative_tokens)
                    const isBlocked = pt.status === 'blocked'
                    const isError = pt.status === 'error'
                    return (
                      <g key={`${pt.timestamp}-${i}`}>
                        {isBlocked && (
                          <line
                            x1={cx}
                            y1={padTop}
                            x2={cx}
                            y2={padTop + plotH}
                            stroke="#ef4444"
                            strokeWidth="1.5"
                            strokeDasharray="3 3"
                          />
                        )}
                        <circle
                          cx={cx}
                          cy={cy}
                          r={isBlocked ? 5.5 : hoveredIdx === i ? 5 : 3.5}
                          fill={isBlocked ? '#ef4444' : isError ? '#f59e0b' : '#10b981'}
                          stroke="#09090B"
                          strokeWidth="1.5"
                          className="cursor-pointer"
                          onMouseEnter={() => setHoveredIdx(i)}
                          onMouseLeave={() => setHoveredIdx(null)}
                        />
                      </g>
                    )
                  })}
                </>
              )}

              {/* Per-request stacked bar mode */}
              {chartMode === 'per_request' && (
                <>
                  {timeline.map((pt, i) => {
                    const slotW = plotW / Math.max(timeline.length, 1)
                    const barW = Math.max(6, Math.min(28, slotW * 0.65))
                    const cx = timeline.length === 1
                      ? padLeft + plotW / 2
                      : padLeft + i * slotW + slotW / 2
                    const isBlocked = pt.status === 'blocked'
                    const promptH = (pt.prompt_tokens / chartStats.yMax) * plotH
                    const completionH = (pt.completion_tokens / chartStats.yMax) * plotH
                    const baseY = padTop + plotH
                    const barHeight = isBlocked
                      ? Math.max(18, ((pt.total_tokens || 200) / chartStats.yMax) * plotH)
                      : Math.max(3, promptH + completionH)

                    return (
                      <g
                        key={`${pt.timestamp}-${i}`}
                        className="cursor-pointer"
                        onMouseEnter={() => setHoveredIdx(i)}
                        onMouseLeave={() => setHoveredIdx(null)}
                      >
                        {isBlocked ? (
                          <>
                            <rect
                              x={cx - barW / 2}
                              y={baseY - barHeight}
                              width={barW}
                              height={barHeight}
                              rx={3}
                              fill="#ef4444"
                              fillOpacity={0.85}
                            />
                            <text
                              x={cx}
                              y={baseY - barHeight - 5}
                              textAnchor="middle"
                              className="fill-red-400 text-[9px] font-bold"
                            >
                              BLOCKED
                            </text>
                          </>
                        ) : (
                          <>
                            <rect
                              x={cx - barW / 2}
                              y={baseY - promptH}
                              width={barW}
                              height={Math.max(2, promptH)}
                              rx={2}
                              fill="#10b981"
                            />
                            <rect
                              x={cx - barW / 2}
                              y={baseY - promptH - completionH}
                              width={barW}
                              height={Math.max(0, completionH)}
                              rx={2}
                              fill="#38bdf8"
                            />
                          </>
                        )}
                      </g>
                    )
                  })}
                </>
              )}

              {/* X-axis labels (first, middle, last) */}
              {timeline.length > 0 && (
                <>
                  <text
                    x={padLeft}
                    y={chartHeight - 8}
                    textAnchor="start"
                    className="fill-zinc-500 text-[10px] font-mono"
                  >
                    {timeline[0].label}
                  </text>
                  {timeline.length > 2 && (
                    <text
                      x={padLeft + plotW / 2}
                      y={chartHeight - 8}
                      textAnchor="middle"
                      className="fill-zinc-500 text-[10px] font-mono"
                    >
                      {timeline[Math.floor(timeline.length / 2)].label}
                    </text>
                  )}
                  {timeline.length > 1 && (
                    <text
                      x={chartWidth - padRight}
                      y={chartHeight - 8}
                      textAnchor="end"
                      className="fill-zinc-500 text-[10px] font-mono"
                    >
                      {timeline[timeline.length - 1].label}
                    </text>
                  )}
                </>
              )}
            </svg>

            {/* Legend */}
            <div className="flex flex-wrap items-center gap-4 mt-2 pt-3 border-t border-[#27272A] text-[11px] text-zinc-400">
              {chartMode === 'cumulative' ? (
                <>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="w-2.5 h-2.5 rounded-full bg-emerald-500" /> Cumulative Tokens
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="w-4 border-t-2 border-dashed border-amber-400" /> Free-Tier Limit
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="w-2.5 h-2.5 rounded-full bg-red-500" /> Blocked / Free Tier Over
                  </span>
                </>
              ) : (
                <>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="w-2.5 h-2.5 rounded-sm bg-emerald-500" /> Prompt Tokens
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="w-2.5 h-2.5 rounded-sm bg-sky-400" /> Completion Tokens
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="w-2.5 h-2.5 rounded-sm bg-red-500" /> Blocked / Quota Over
                  </span>
                </>
              )}
            </div>

            {/* Active Hovered Point Inspector */}
            {hoveredPoint && (
              <div className="mt-3 p-3 rounded-lg border border-[#27272A] bg-[#09090B] text-xs flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2">
                  {hoveredPoint.status === 'blocked' ? (
                    <AlertOctagon className="w-4 h-4 text-red-400 flex-shrink-0" />
                  ) : (
                    <CheckCircle2 className="w-4 h-4 text-emerald-400 flex-shrink-0" />
                  )}
                  <div>
                    <span className="font-semibold text-white">{hoveredPoint.agent}</span>
                    <span className="text-zinc-500 ml-2 font-mono">{formatTimestamp(hoveredPoint.timestamp)}</span>
                    {hoveredPoint.masked_key && (
                      <span className="text-zinc-500 ml-2 font-mono">({hoveredPoint.masked_key})</span>
                    )}
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-3 font-mono text-[11px]">
                  <span className="text-emerald-400">+{formatNumber(hoveredPoint.total_tokens)} tok</span>
                  <span className="text-zinc-400">
                    ({formatNumber(hoveredPoint.prompt_tokens)} in / {formatNumber(hoveredPoint.completion_tokens)} out)
                  </span>
                  <span className="text-zinc-400">Σ {formatNumber(hoveredPoint.cumulative_tokens)}</span>
                  <span className="text-zinc-500">{hoveredPoint.latency_ms}ms</span>
                </div>
                {hoveredPoint.block_reason && (
                  <p className="w-full text-[11px] text-red-300 mt-1">
                    Blocked reason: {hoveredPoint.block_reason}
                  </p>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Breakdown & Key History */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* Usage by Agent */}
        <div className="card p-5">
          <h3 className="text-sm font-semibold text-white mb-3">Token Usage by Agent</h3>
          {byAgent.length === 0 ? (
            <p className="text-xs text-zinc-500">No agent telemetry yet.</p>
          ) : (
            <div className="space-y-3">
              {byAgent.map((item) => {
                const pct = Math.max(4, Math.round((item.total_tokens / maxAgentTokens) * 100))
                return (
                  <div key={item.agent}>
                    <div className="flex items-center justify-between text-xs mb-1">
                      <span className="font-mono text-zinc-300">{item.agent}</span>
                      <span className="font-mono text-zinc-400">
                        {formatNumber(item.total_tokens)} tok · {item.requests} req
                        {item.blocked_count > 0 && (
                          <span className="text-red-400 ml-1">({item.blocked_count} blocked)</span>
                        )}
                      </span>
                    </div>
                    <div className="w-full h-2 rounded-full bg-zinc-800 overflow-hidden">
                      <div
                        className="h-full rounded-full bg-emerald-500"
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </div>

        {/* Key Sessions & Block History */}
        <div className="card p-5">
          <h3 className="text-sm font-semibold text-white mb-3">API Key History & Block Events</h3>
          {keyHistory.length === 0 ? (
            <p className="text-xs text-zinc-500">No API key activity recorded yet.</p>
          ) : (
            <div className="space-y-2.5 max-h-72 overflow-y-auto pr-1">
              {keyHistory.map((item) => (
                <div
                  key={item.key_fingerprint}
                  className="p-3 rounded-lg border border-[#27272A] bg-[#09090B] space-y-1.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <KeyRound className="w-3.5 h-3.5 text-zinc-500 flex-shrink-0" />
                      <span className="text-xs font-semibold text-white truncate">{item.label || 'Gemini Key'}</span>
                      <span className="text-[11px] font-mono text-zinc-500">{item.masked_key || item.key_fingerprint}</span>
                    </div>
                    <StatusBadge status={item.status} />
                  </div>
                  <div className="flex flex-wrap items-center gap-3 text-[11px] text-zinc-400 font-mono">
                    <span>{formatNumber(item.tokens_consumed)} tokens</span>
                    <span>{item.requests} requests</span>
                    {item.blocked_count > 0 && (
                      <span className="text-red-400">{item.blocked_count} block{item.blocked_count === 1 ? '' : 's'}</span>
                    )}
                    {item.last_used_at && (
                      <span className="inline-flex items-center gap-1 text-zinc-500">
                        <Clock className="w-3 h-3" /> {formatTimestamp(item.last_used_at)}
                      </span>
                    )}
                  </div>
                  {item.block_reason && (
                    <p className="text-[11px] text-red-400 truncate" title={item.block_reason}>
                      {item.blocked_at ? `Blocked ${formatTimestamp(item.blocked_at)}: ` : ''}
                      {item.block_reason}
                    </p>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </section>
  )
}
