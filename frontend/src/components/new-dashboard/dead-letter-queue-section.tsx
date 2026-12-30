/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { replayRejection } from "@/lib/dashboard-manual-replay";
import { useState } from "react";
import { RotateCcw } from 'lucide-react';
import { StatusPill } from './ui-primitives';
import { PlanUpgradeNotice } from './plan-upgrade';
export function DeadLetterQueueSection({
  eligibleIds = [], dlqEvents, autoReplayEnabledCount, endpoints, setActiveNav, handleBulkReplay,
  replayAccess, isSandboxEnv, setSelectedEventId, live, handleReplayEvent, deadLetterQueue,
  canLiveReplay, canLiveBulk, bulkCount, pendingBulkRetry, acceptedBulkCount, acceptedTrackingUnavailable, bulkReplayReceipts, clearBulkResult,
}) {
  const [query, setQuery] = useState("");
  const [code, setCode] = useState("");
  const [checked, setChecked] = useState([]);
  const visible = live ? dlqEvents.filter(ev =>
    (!code || String(ev.httpCode) === code) && ev.id.toLowerCase().includes(query.trim().toLowerCase())) : dlqEvents;
  const choices = visible.filter(ev => eligibleIds.includes(ev.id)).map(ev => ev.id);
  const selection = choices.filter(id => !checked.length || checked.includes(id)).slice(0,25);
  const count = pendingBulkRetry ? bulkCount : selection.length;
  return (
          <div className="space-y-4">
            {/* Auto-Replay Policy Summary Bar */}
            <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-wrap items-center justify-between gap-3">
              <div className="space-y-1">
                <div className="flex items-center gap-2">
                  <h2 className="text-sm font-semibold text-zinc-100">
                    Dead Letter Queue & Outage Recovery ({live ? deadLetterQueue.count ?? "—" : dlqEvents.length})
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
                  onClick={() => handleBulkReplay(selection)}
                  disabled={live ? !canLiveBulk || !count : dlqEvents.length === 0 || !replayAccess.bulk || !isSandboxEnv}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 text-xs font-medium text-white cursor-pointer"
                >
                  <RotateCcw className="w-3.5 h-3.5" />
                  {live ? (pendingBulkRetry==="sending" ? "Submitting Bulk Replay" : pendingBulkRetry ? "Resume Bulk Replay" : "Bulk Replay Failed") + " (" + count + ")" : "Bulk Replay All (" + dlqEvents.length + ")"}
                </button>
              </div>
            </div>

            {!live && <PlanUpgradeNotice feature="bulk_replay" />}
            {live && <p className="text-xs text-zinc-400">Manual replay creates a new metered event. Bulk replay selects up to 25 actionable failed HTTP deliveries on this page, not polling or retrying events.</p>}
            {live && <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-zinc-400">
              <span role="status">{deadLetterQueue.phase==="loading" ? "Loading dead letter queue…" :
                deadLetterQueue.phase==="unavailable" ? "Dead letter queue unavailable." :
                deadLetterQueue.count===0 ? "0 actionable deliveries" :
                `Showing ${(deadLetterQueue.page-1)*25+1}–${(deadLetterQueue.page-1)*25+dlqEvents.length} of ${deadLetterQueue.count} actionable deliveries`}</span>
              <div className="flex flex-wrap gap-2">
                <button type="button" onClick={deadLetterQueue.refresh} disabled={deadLetterQueue.phase==="loading"}
                  className="border border-zinc-700 rounded px-2.5 py-1.5 disabled:opacity-40">Refresh Queue</button>
                <button type="button" onClick={()=>deadLetterQueue.setPage(deadLetterQueue.page-1)}
                  disabled={!deadLetterQueue.hasPrevious} className="border border-zinc-700 rounded px-2.5 py-1.5 disabled:opacity-40">Previous Page</button>
                <button type="button" onClick={()=>deadLetterQueue.setPage(deadLetterQueue.page+1)}
                  disabled={!deadLetterQueue.hasNext} className="border border-zinc-700 rounded px-2.5 py-1.5 disabled:opacity-40">Next Page</button>
                {deadLetterQueue.phase==="unavailable" && deadLetterQueue.page>1 &&
                  <button type="button" onClick={()=>deadLetterQueue.setPage(1)} className="border border-zinc-700 rounded px-2.5 py-1.5">First Page</button>}
              </div>
            </div>}
            {live && <div className="flex flex-wrap gap-2 items-center text-xs">
              <input aria-label="Filter this page by event ID" placeholder="Event ID on this page" value={query}
                onChange={e=>{setQuery(e.target.value);setChecked([])}} className="bg-zinc-950 border border-zinc-800 rounded-lg px-3 py-2"/>
              <select aria-label="Filter this page by HTTP status" value={code} onChange={e=>{setCode(e.target.value);setChecked([])}}
                className="bg-zinc-950 border border-zinc-800 rounded-lg px-3 py-2">
                <option value="">All HTTP codes</option>
                {[...new Set(dlqEvents.map(ev=>ev.httpCode).filter(Number.isInteger))].sort().map(n=><option key={n} value={n}>HTTP {n}</option>)}
              </select>
              <span>{visible.length} matching · {choices.length} eligible on this page</span>
              {checked.length>0 && <button onClick={()=>setChecked([])}>Clear selection</button>}
              {pendingBulkRetry && <p className="w-full text-zinc-400">Resume uses the original {count} event IDs, even if this page has changed. Filters only apply to new requests.</p>}
            </div>}
            {live && pendingBulkRetry==="pending" && <p role="status" className="text-xs text-amber-300">{acceptedTrackingUnavailable ?
              "Replay tracking could not be saved in this browser. Resume the same bulk replay request ID to avoid charging accepted items again, or explicitly clear browser tracking for this project. A new manual replay is metered." :
              "A bulk replay is awaiting confirmation. Resume the same request ID to avoid charging accepted items again. A new manual replay is metered."}</p>}
            {live && acceptedBulkCount>0 && <div className="rounded-lg border border-indigo-500/25 p-3 text-xs space-y-2 text-zinc-300">
              <p role="status">{acceptedBulkCount} deliveries on this page already have accepted replay requests. They remain in the queue until recovery is confirmed.</p>
              {!pendingBulkRetry && <button type="button" onClick={clearBulkResult} className="border border-zinc-700 rounded px-2 py-1">
                Allow another paid replay (may charge again)</button>}
            </div>}
            {live && bulkReplayReceipts && (
              <div className="p-3 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-2 text-xs">
                <h3 className="font-semibold">Bulk Replay Receipts</h3>
                {bulkReplayReceipts.map(item=><p key={item.source_id} className="font-mono break-all">
                  {item.source_id}: {item.id ? "Accepted — new event "+item.id : replayRejection(item) ? "Rejected — "+replayRejection(item) : "Not accepted or unconfirmed ("+item.code+")"}
                </p>)}
              </div>
            )}
            {live && pendingBulkRetry==="pending" && <button type="button" onClick={clearBulkResult} className="border border-zinc-700 rounded px-2 py-1 text-xs">{acceptedTrackingUnavailable ? "Clear browser replay tracking (may charge again)" : "Clear receipt and start new bulk replay (may charge again)"}</button>}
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
                  {visible.map((ev) => {
                    const ep = endpoints.find((d) => d.id === ev.destinationId);
                    const isAuto = replayAccess.automatic && !!ep?.autoReplay?.enabled;
                    return (
                      <tr
                        key={ev.id}
                        onClick={() => setSelectedEventId(ev.id)}
                        className="hover:bg-zinc-900/50 cursor-pointer"
                      >
                        <td className="py-3 px-4">
                          {live && <input type="checkbox" className="mr-2" aria-label={"Select event "+ev.id}
                            disabled={!!pendingBulkRetry || !choices.includes(ev.id) || (!checked.includes(ev.id) && checked.length>=25)}
                            checked={checked.includes(ev.id) && choices.includes(ev.id)}
                            onClick={e=>e.stopPropagation()} onChange={e=>setChecked(e.target.checked ? [...checked,ev.id] : checked.filter(id=>id!==ev.id))}/>}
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
                        {live ? (deadLetterQueue.phase === "loading" ? <div role="status" aria-label="Loading dead letter queue" className="h-4 rounded bg-zinc-800 motion-safe:animate-pulse"/> : deadLetterQueue.phase==="unavailable" ? 'Dead letter queue unavailable.' : 'No actionable failed deliveries.') : 'Dead Letter Queue is empty — all accepted events have been delivered.'}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
  );
}
