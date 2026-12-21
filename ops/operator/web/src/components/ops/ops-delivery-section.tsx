'use client';

import React from 'react';
import { formatWait, numFmt } from './ops-format';
import { KpiCard, Panel, StatusPill } from './ops-primitives';
import type { FailedDeliveryRow, OpsOverviewSnapshot, PollingStreamRow } from './ops-types';

export function OpsDeliverySection({
  delivery,
  openFailedCount,
  failedDeliveries,
  pollingStreams,
  copiedId,
  onCopyEventId,
}: {
  delivery: OpsOverviewSnapshot['delivery'];
  openFailedCount: number;
  failedDeliveries: FailedDeliveryRow[];
  pollingStreams: PollingStreamRow[];
  copiedId: string | null;
  onCopyEventId: (eventId: string) => void;
}) {
  const PREVIEW_POLLING = pollingStreams;
  const handleCopyEventId = onCopyEventId;
  return (
    <div className="grid gap-4">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard label="Ready now" value={numFmt.format(delivery.queue.due)} meta="Eligible for dispatch" />
        <KpiCard label="Scheduled retry" value={numFmt.format(delivery.queue.scheduled)} meta="In backoff window" />
        <KpiCard label="In progress" value={numFmt.format(delivery.queue.delivering)} meta={`${numFmt.format(delivery.queue.expired)} expired leases`} />
        <KpiCard label="Failed / DLQ" value={numFmt.format(openFailedCount)} meta="Read-only diagnostics" />
      </div>

      <Panel>
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 px-4 py-3">
          <div>
            <h2 className="m-0 text-xs font-semibold">Failed deliveries (read-only diagnostics)</h2>
            <p className="m-0 text-xs text-zinc-500">Customers replay their own events from their dashboard to avoid accidental duplicate side effects.</p>
          </div>
          <StatusPill>Read-only</StatusPill>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-[12.5px]">
            <thead>
              <tr className="border-b border-zinc-800 bg-[#0c0c0e] font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                <th className="px-4 py-2.5">Event</th>
                <th className="px-4 py-2.5">Workspace</th>
                <th className="px-4 py-2.5">Destination</th>
                <th className="px-4 py-2.5">Error</th>
                <th className="px-4 py-2.5">State</th>
                <th className="px-4 py-2.5 text-right">Actions</th>
              </tr>
            </thead>
            <tbody>
              {failedDeliveries.map(f => (
                <tr key={f.eventId} className="border-b border-zinc-800/70 last:border-b-0 hover:bg-white/2">
                  <td className="px-4 py-2.5">
                    <div className="font-mono text-zinc-200">{f.eventId}</div>
                    <div className="font-mono text-[10.5px] text-zinc-500">{f.eventType} · {f.attempts} attempts</div>
                  </td>
                  <td className="px-4 py-2.5">{f.ws}</td>
                  <td className="max-w-55 truncate px-4 py-2.5 font-mono text-xs text-zinc-300" title={f.destination}>{f.destination}</td>
                  <td className="px-4 py-2.5 text-xs text-rose-300">{f.statusCode ? `HTTP ${f.statusCode}: ` : ''}{f.lastError}</td>
                  <td className="px-4 py-2.5">
                    <StatusPill tone={f.state === 'replayed' ? 'emerald' : f.state === 'paused' ? 'amber' : 'rose'}>
                      {f.state}
                    </StatusPill>
                  </td>
                  <td className="px-4 py-2.5 text-right">
                    <button
                      type="button"
                      onClick={() => handleCopyEventId(f.eventId)}
                      className="rounded-md border border-zinc-700 bg-zinc-900 px-2.5 py-1 text-[11px] font-medium text-zinc-200 hover:bg-zinc-800"
                    >
                      {copiedId === f.eventId ? 'Copied' : 'Copy ID'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>

      <Panel>
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 px-4 py-3">
          <div>
            <h2 className="m-0 text-xs font-semibold">Durable polling streams</h2>
            <p className="m-0 text-xs text-zinc-500">Active consumer groups, offset lag, oldest unacknowledged age and retention gaps.</p>
          </div>
          <StatusPill tone="emerald">No extra credits on poll/ack</StatusPill>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left">
            <thead>
              <tr className="border-b border-zinc-800 bg-[#0c0c0e] font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                <th className="px-4 py-2.5">Workspace / Project</th>
                <th className="px-4 py-2.5">Consumer Group</th>
                <th className="px-4 py-2.5 text-right">Backlog</th>
                <th className="px-4 py-2.5 text-right">Oldest Unack</th>
                <th className="px-4 py-2.5 text-right">Retention Floor</th>
                <th className="px-4 py-2.5">Health</th>
              </tr>
            </thead>
            <tbody>
              {PREVIEW_POLLING.map(p => (
                <tr key={p.ws + p.group} className="border-b border-zinc-800/70 text-[12.5px] last:border-b-0 hover:bg-white/2">
                  <td className="px-4 py-2.5">{p.ws}</td>
                  <td className="px-4 py-2.5 font-mono text-zinc-300">{p.group}</td>
                  <td className="px-4 py-2.5 text-right font-mono">{numFmt.format(p.backlog)}</td>
                  <td className="px-4 py-2.5 text-right font-mono">{formatWait(p.oldestSec)}</td>
                  <td className="px-4 py-2.5 text-right font-mono">{p.floor}</td>
                  <td className="px-4 py-2.5">
                    <StatusPill tone={p.health === 'Healthy' ? 'emerald' : p.health === 'Lagging' ? 'amber' : 'rose'}>
                      {p.health}
                    </StatusPill>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  );
}
