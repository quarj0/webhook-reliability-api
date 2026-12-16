import { DashboardMetrics, DashboardMonitoring } from "../dashboard-frame";
import { Copy, Check, Plus, ArrowUpRight, ArrowDownRight } from "lucide-react";
import { StatusPill } from "./primitives";

export function DeliveryOverviewSection({
  dlqEvents,
  timeWindow,
  setTimeWindow,
  trafficSeries,
  maxTrafficVal,
  endpoints,
  events,
  liveStreamActive,
  setLiveStreamActive,
  copiedId,
  onCopySecret,
  onToggleEndpoint,
  onOpenAddDestModal,
  onSelectEvent,
  onNavigate,
  isSandboxEnv,
  hasSampleTelemetry,
}) {
  const kpis = [
    {
      label: 'Total Accepted (24h)',
      value: hasSampleTelemetry ? '14,820' : events.length.toLocaleString(),
      delta: hasSampleTelemetry ? '+12.4%' : 'No traffic',
      positive: true,
      sub: 'Transactional durable intake',
    },
    {
      label: 'Delivery Success Rate',
      value: hasSampleTelemetry ? '99.94%' : '—',
      delta: hasSampleTelemetry ? '+0.06%' : '—',
      positive: true,
      sub: '2xx acknowledged on 1st attempt',
    },
    {
      label: 'End-to-End Latency (p95)',
      value: hasSampleTelemetry ? '142ms' : '—',
      delta: hasSampleTelemetry ? '-18ms' : '—',
      positive: true,
      sub: 'Intake to receiver response',
    },
    {
      label: 'Retrying / DLQ Queue',
      value: `${dlqEvents.length}`,
      delta: dlqEvents.length > 0 ? 'Attention' : 'Clear',
      positive: dlqEvents.length === 0,
      sub: 'Eligible for automatic or manual replay',
    },
  ];

  return (
    <div className="space-y-6">
      {isSandboxEnv && (
        <div className="px-4 py-2.5 rounded-xl bg-amber-500/10 border border-amber-500/25 flex items-center justify-between gap-3 text-xs">
          <span className="text-amber-200">
            <strong>Testing Sandbox Active:</strong> Displaying isolated mock telemetry and synthetic event IDs (`evt_test_...`).
          </span>
          <span className="font-mono text-[11px] text-amber-300">No live endpoints affected</span>
        </div>
      )}

      {/* 4 KPI Cards */}
      <DashboardMetrics>
        {kpis.map((kpi) => (
          <div
            key={kpi.label}
            className="space-y-2"
          >
            <dt className="flex items-center justify-between gap-2 text-xs">
              <span>{kpi.label}</span>
              <span
                className={`inline-flex items-center gap-0.5 font-mono text-[11px] ${
                  kpi.positive ? 'text-emerald-400' : 'text-amber-300'
                }`}
              >
                {kpi.positive ? (
                  <ArrowUpRight className="w-3 h-3" />
                ) : (
                  <ArrowDownRight className="w-3 h-3" />
                )}
                {kpi.delta}
              </span>
            </dt>
            <dd>{kpi.value}</dd>
            <dd><small>{kpi.sub}</small></dd>
          </div>
        ))}
      </DashboardMetrics>

      {/* Traffic & Outcome Stacked Bar Chart + Live Stream */}
      <DashboardMonitoring>
        <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-col justify-between space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-sm font-semibold text-zinc-100">
                Delivery Throughput & Retry Outcomes
              </h2>
              <p className="text-xs text-zinc-400 mt-0.5">
                Stacked delivery status across active destinations
              </p>
            </div>
            <div className="flex items-center gap-1 bg-[#09090b] p-1 rounded-lg border border-zinc-800">
              {['1h', '24h', '7d', '30d'].map((win) => (
                <button
                  key={win}
                  type="button"
                  onClick={() => setTimeWindow(win)}
                  className={`px-2.5 py-1 rounded text-xs font-mono cursor-pointer ${
                    timeWindow === win
                      ? 'bg-indigo-600 text-white'
                      : 'text-zinc-400 hover:text-zinc-200'
                  }`}
                >
                  {win}
                </button>
              ))}
            </div>
          </div>

          <div className="h-48 flex items-end gap-3 pt-4 px-2">
            {trafficSeries.map((pt) => {
              const delH = Math.max(6, Math.round((pt.delivered / maxTrafficVal) * 150));
              const retH = Math.max(2, Math.round((pt.retried / maxTrafficVal) * 150));
              const failH = Math.max(1, Math.round((pt.failed / maxTrafficVal) * 150));
              return (
                <div key={pt.label} className="flex-1 flex flex-col items-center gap-2">
                  <div className="w-full max-w-[44px] flex flex-col-reverse rounded-t overflow-hidden">
                    <div
                      style={{ height: `${delH}px` }}
                      className="bg-emerald-500/80 hover:bg-emerald-400 transition-all"
                      title={`Delivered: ${pt.delivered.toLocaleString()}`}
                    />
                    <div
                      style={{ height: `${retH}px` }}
                      className="bg-amber-400/85"
                      title={`Retried: ${pt.retried.toLocaleString()}`}
                    />
                    <div
                      style={{ height: `${failH}px` }}
                      className="bg-rose-500/90"
                      title={`Failed: ${pt.failed.toLocaleString()}`}
                    />
                  </div>
                  <span className="text-[11px] font-mono text-zinc-500">{pt.label}</span>
                </div>
              );
            })}
          </div>

          <div className="flex items-center justify-between pt-2 border-t border-zinc-800/80 text-[11px] text-zinc-400">
            <div className="flex items-center gap-4">
              <span className="flex items-center gap-1.5">
                <span className="w-2.5 h-2.5 rounded-xs bg-emerald-500" /> Delivered
              </span>
              <span className="flex items-center gap-1.5">
                <span className="w-2.5 h-2.5 rounded-xs bg-amber-400" /> Retried
              </span>
              <span className="flex items-center gap-1.5">
                <span className="w-2.5 h-2.5 rounded-xs bg-rose-500" /> Failed / DLQ
              </span>
            </div>
            <button
              type="button"
              onClick={() => onNavigate('logs')}
              className="text-indigo-400 hover:text-indigo-300 font-mono cursor-pointer"
            >
              Open Full Logs →
            </button>
          </div>
        </div>

        {/* Real-Time Incoming Event Stream */}
        <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-col justify-between space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <span
                className={`w-2 h-2 rounded-full ${
                  liveStreamActive ? 'bg-emerald-400 animate-ping' : 'bg-zinc-600'
                }`}
              />
              <h2 className="text-sm font-semibold text-zinc-100">Live Event Stream</h2>
            </div>
            <button
              type="button"
              onClick={() => setLiveStreamActive((v) => !v)}
              className="px-2.5 py-1 rounded bg-zinc-900 hover:bg-zinc-800 border border-zinc-800 text-[11px] font-mono text-zinc-300 cursor-pointer"
            >
              {liveStreamActive ? 'Pause' : 'Resume'}
            </button>
          </div>

          <div className="space-y-2 max-h-56 overflow-y-auto pr-1">
            {events.slice(0, 6).map((ev) => (
              <button
                key={ev.id}
                type="button"
                onClick={() => onSelectEvent(ev.id)}
                className="w-full text-left p-2.5 rounded-lg bg-[#09090b] hover:bg-zinc-900/90 border border-zinc-800/90 transition-colors cursor-pointer"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-[11px] text-indigo-300 truncate">
                    {ev.eventType}
                  </span>
                  <span className="font-mono text-[10px] text-zinc-500 shrink-0">
                    {ev.relativeTime}
                  </span>
                </div>
                <div className="flex items-center justify-between mt-1 text-[11px]">
                  <span className="text-zinc-400 truncate">{ev.destinationName}</span>
                  <span
                    className={`font-mono ${
                      ev.httpCode < 300 ? 'text-emerald-400' : 'text-amber-300'
                    }`}
                  >
                    {ev.httpCode} • {ev.latencyMs}ms
                  </span>
                </div>
              </button>
            ))}
          </div>

          {events.length === 0 && <div className="rounded-lg border border-dashed border-zinc-800 bg-[#09090b] px-4 py-10 text-center">
            <p className="text-xs font-medium text-zinc-300">No events received yet</p>
            <p className="mt-1.5 text-[11px] text-zinc-500">Register a destination to start testing webhook delivery.</p>
          </div>}
          <button
            type="button"
            onClick={() => onNavigate('test-studio')}
            className="w-full py-2 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-800 text-xs text-zinc-300 cursor-pointer"
          >
            Dispatch Synthetic Event
          </button>
        </div>
      </DashboardMonitoring>

      {/* Configured Destination Endpoints Table */}
      <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
        <div className="p-4 border-b border-zinc-800/90 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-zinc-100">Configured Destination Endpoints</h2>
            <p className="text-xs text-zinc-400 mt-0.5">
              Real-time delivery health, HMAC signing credentials, and circuit status
            </p>
          </div>
          <button
            type="button"
            onClick={onOpenAddDestModal}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5" />
            Add Destination
          </button>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500 bg-[#0c0c0e]">
                <th className="py-2.5 px-4">Endpoint</th>
                <th className="py-2.5 px-4">Status</th>
                <th className="py-2.5 px-4">Success / Latency</th>
                <th className="py-2.5 px-4">Signing Secret</th>
                <th className="py-2.5 px-4 text-right">Controls</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/70 text-xs">
              {endpoints.map((ep) => (
                <tr key={ep.id} className="hover:bg-zinc-900/50">
                  <td className="py-3 px-4">
                    <div className="font-medium text-zinc-100">{ep.name}</div>
                    <div className="font-mono text-[11px] text-zinc-500 truncate max-w-xs">
                      {ep.url}
                    </div>
                  </td>
                  <td className="py-3 px-4">
                    <StatusPill status={ep.status} />
                  </td>
                  <td className="py-3 px-4 font-mono text-zinc-300">
                    {ep.successRate}% • {ep.avgLatency}ms
                  </td>
                  <td className="py-3 px-4 font-mono text-[11px] text-zinc-400">
                    <div className="flex items-center gap-2">
                      <span>{ep.secret.slice(0, 12)}...</span>
                      <button
                        type="button"
                        onClick={() => onCopySecret(ep.secret, ep.id)}
                        className="text-zinc-400 hover:text-zinc-200 cursor-pointer"
                        title="Copy Signing Secret"
                      >
                        {copiedId === ep.id ? (
                          <Check className="w-3.5 h-3.5 text-emerald-400" />
                        ) : (
                          <Copy className="w-3.5 h-3.5" />
                        )}
                      </button>
                    </div>
                  </td>
                  <td className="py-3 px-4 text-right">
                    <button
                      type="button"
                      onClick={() => onToggleEndpoint(ep.id)}
                      className="px-2.5 py-1 rounded bg-zinc-900 hover:bg-zinc-800 border border-zinc-800 text-[11px] text-zinc-200 cursor-pointer"
                    >
                      {ep.status === 'Paused' ? 'Resume' : 'Pause'}
                    </button>
                  </td>
                </tr>
              ))}
              {endpoints.length === 0 && <tr>
                <td colSpan={5} className="py-10 text-center text-zinc-500">No destination endpoints registered in this environment yet.</td>
              </tr>}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
