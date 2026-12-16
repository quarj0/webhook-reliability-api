import { DashboardOutcomeChart, DashboardStreamLine, DashboardTelemetryMetrics, DashboardTelemetryPanel, DashboardTimeRange } from "../dashboard-telemetry";
import { DashboardMonitoring } from "../dashboard-frame";
import { Copy, Check, Plus } from "lucide-react";
import { StatusPill } from "./primitives";

export function DeliveryOverviewSection({
  timeWindow,
  setTimeWindow,
  trafficSeries,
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
  headlineMetrics,
  canAutoReplay,
}) {
  const metrics = [
    { value: headlineMetrics.accepted.toLocaleString(), detail: 'Accepted by the webhook intake' },
    { value: headlineMetrics.success, detail: 'Share of completed events delivered' },
    { value: headlineMetrics.p95, detail: 'Intake to receiver response' },
    { value: headlineMetrics.pendingOrFailed.toLocaleString(), detail: 'Pending or failed delivery outcomes' },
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

      <DashboardTelemetryMetrics metrics={metrics} />
      <DashboardMonitoring>
        <DashboardTelemetryPanel title="Delivery Throughput & Outcomes"
          description="Delivery status by time accepted."
          actions={<DashboardTimeRange current={timeWindow} onChange={setTimeWindow} />}
          footer={<button type="button" onClick={() => onNavigate('logs')}>Open Delivery Inspector</button>}>
          <DashboardOutcomeChart buckets={trafficSeries} />
        </DashboardTelemetryPanel>
        <DashboardTelemetryPanel title="Live Event Stream"
          actions={<button type="button" className="hs-telemetry-pause" aria-pressed={!liveStreamActive}
            onClick={() => setLiveStreamActive(value => !value)}>{liveStreamActive ? 'Pause' : 'Resume'}</button>}
          footer={<button type="button" onClick={() => onNavigate('test-studio')}>Send Test Event</button>}>
          {events.length ? <div className="hs-telemetry-stream">
            {events.slice(0, 6).map(event => <button key={event.id} type="button" onClick={() => onSelectEvent(event.id)}>
              <DashboardStreamLine event={event.eventType} time={event.relativeTime} destination={event.destinationName}
                outcome={event.status} tone={event.status === 'Delivered' ? 'success' : 'warning'} />
            </button>)}
          </div> : <p className="hs-telemetry-empty">No recent deliveries. Your first event will appear here.</p>}
        </DashboardTelemetryPanel>
      </DashboardMonitoring>

      {/* Configured Destination Endpoints Table */}
      <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
        <div className="p-4 border-b border-zinc-800/90 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-zinc-100">Configured Destination Endpoints</h2>
            <p className="text-xs text-zinc-400 mt-0.5">
              Real-time delivery health, auto-replay mode, and HMAC signing credentials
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
                <th className="py-2.5 px-4">Status &amp; Recovery</th>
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
                    <span className="hs-recovery-badge" data-on={Boolean(canAutoReplay && ep.status !== 'Paused' && (ep.autoReplay?.enabled ?? ep.deliveryPolicy?.autoReplay))}>
                      {canAutoReplay && (ep.autoReplay?.enabled ?? ep.deliveryPolicy?.autoReplay)
                        ? ep.status === 'Paused' ? 'Auto-Replay Paused' : 'Auto-Replay ON' : 'Manual Only'}
                    </span>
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
