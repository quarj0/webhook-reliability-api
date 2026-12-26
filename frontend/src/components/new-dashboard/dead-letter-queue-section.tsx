/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { RotateCcw } from 'lucide-react';
import { StatusPill } from './ui-primitives';
import { PlanUpgradeNotice } from './plan-upgrade';
export function DeadLetterQueueSection({
  dlqEvents, autoReplayEnabledCount, endpoints, setActiveNav, handleBulkReplay,
  replayAccess, isSandboxEnv, setSelectedEventId, live, handleReplayEvent, liveResources,
  canLiveReplay, canLiveBulk, bulkCount, pendingBulkRetry, bulkReplayReceipts, clearBulkResult,
}) {
  return (
          <div className="space-y-4">
            {/* Auto-Replay Policy Summary Bar */}
            <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-wrap items-center justify-between gap-3">
              <div className="space-y-1">
                <div className="flex items-center gap-2">
                  <h2 className="text-sm font-semibold text-zinc-100">
                    Dead Letter Queue & Outage Recovery ({dlqEvents.length})
                  </h2>
                  <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 font-mono text-[10px]">
                    {live ? "Confirmed Auto-Replay Active on" : "Auto-Replay Active on"} {autoReplayEnabledCount}/{endpoints.length} Destinations
                  </span>
                </div>
                <p className="text-xs text-zinc-400">
                  {live ? (
                    <>Only eligible terminal receiver HTTP 5xx failures can be recovered automatically after a subsequent successful delivery, within the configured cap and recovery window. Ordinary retries are separate.</>
                  ) : (
                    <>Destinations with <strong>Auto-Replay</strong> enabled drain their DLQ automatically once healthy (zero duplicate credit charges). Opt-out endpoints remain parked here until you trigger manual replay.</>
                  )}
                </p>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setActiveNav('destinations')}
                  className="px-3 py-2 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-xs text-zinc-200 cursor-pointer"
                >
                  Configure Policies
                </button>
                <button
                  type="button"
                  onClick={handleBulkReplay}
                  disabled={live ? !canLiveBulk : dlqEvents.length === 0 || !replayAccess.bulk || !isSandboxEnv}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 text-xs font-medium text-white cursor-pointer"
                >
                  <RotateCcw className="w-3.5 h-3.5" />
                  {live ? (pendingBulkRetry ? "Retry Bulk Request" : "Bulk Replay Failed") + " (" + bulkCount + ")" : "Bulk Replay All (" + dlqEvents.length + ")"}
                </button>
              </div>
            </div>

            <PlanUpgradeNotice feature="bulk_replay" included={live ? liveResources.replayCapabilities?.included : undefined} />
            {live && <p className="text-xs text-zinc-400">Manual replay creates a new metered event. Bulk replay selects up to 25 loaded failed HTTP deliveries, not polling or retrying events.</p>}
            {live && pendingBulkRetry && <p role="status" className="text-xs text-amber-300">A bulk request has unconfirmed or unsuccessful items. Retry the same request to avoid charging accepted items again.</p>}
            {live && bulkReplayReceipts && (
              <div className="p-3 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-2 text-xs">
                <h3 className="font-semibold">Bulk Replay Receipts</h3>
                {bulkReplayReceipts.map(item=><p key={item.source_id} className="font-mono break-all">
                  {item.source_id}: {item.id ? "Accepted — new event "+item.id : "Not accepted or unconfirmed ("+item.code+")"}
                </p>)}
                {pendingBulkRetry && <button type="button" onClick={clearBulkResult} className="border border-zinc-700 rounded px-2 py-1">Clear receipt and start new request (may charge again)</button>}
              </div>
            )}
            <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500 bg-[#0c0c0e]">
                    <th className="py-2.5 px-4">State</th>
                    <th className="py-2.5 px-4">Event ID & Type</th>
                    <th className="py-2.5 px-4">Destination & Policy</th>
                    <th className="py-2.5 px-4">Failure Reason</th>
                    <th className="py-2.5 px-4 text-right">Recovery</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-800/70 text-xs">
                  {dlqEvents.map((ev) => {
                    const ep = endpoints.find((d) => d.id === ev.destinationId);
                    const isAuto = replayAccess.automatic && !!ep?.autoReplay?.enabled;
                    return (
                      <tr
                        key={ev.id}
                        onClick={() => setSelectedEventId(ev.id)}
                        className="hover:bg-zinc-900/50 cursor-pointer"
                      >
                        <td className="py-3 px-4">
                          <StatusPill status={ev.status} />
                        </td>
                        <td className="py-3 px-4 font-mono">
                          <div className="text-zinc-100">{ev.id}</div>
                          <div className="text-indigo-300 text-[11px]">{ev.eventType}</div>
                        </td>
                        <td className="py-3 px-4">
                          <div className="text-zinc-200 font-medium">{ev.destinationName}</div>
                          <div className="mt-1">
                            <StatusPill
                              status={live ? (ep?.autoReplay?.status ?? 'Auto-Replay Unavailable') : isAuto ? 'Auto-Replay ON' : 'Manual Only'}
                            />
                          </div>
                        </td>
                        <td className="py-3 px-4 text-zinc-400">
                          {ev.attempts.at(-1)?.note || (typeof ev.httpCode === "number" ? "HTTP "+ev.httpCode : "—")}
                        </td>
                        <td className="py-3 px-4 text-right">
                          <button
                            type="button"
                            disabled={live && !canLiveReplay?.(ev.id)}
                            onClick={(e) => {
                              e.stopPropagation();
                              handleReplayEvent(ev.id);
                            }}
                            className="px-2.5 py-1 rounded bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-[11px] text-zinc-200 cursor-pointer"
                          >
                            Replay Now
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                  {dlqEvents.length === 0 && (
                    <tr>
                      <td colSpan={5} className="py-12 text-center text-zinc-500">
                        {live ? (liveResources.historyPhase === "loading" ? <div role="status" aria-label="Loading delivery history" className="h-4 rounded bg-zinc-800 motion-safe:animate-pulse"/> : liveResources.eventCount === null ? 'Delivery history unavailable.' : 'No failed or retrying events in the loaded history.') : 'Dead Letter Queue is empty — all accepted events have been delivered.'}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
  );
}
