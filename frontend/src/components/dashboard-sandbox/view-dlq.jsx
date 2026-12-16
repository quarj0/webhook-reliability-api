import { RotateCcw } from "lucide-react";
import { StatusPill } from "./primitives";
import { AutoReplayBadge, readSandboxAutoReplay } from "./view-destinations";

export function SandboxDlq({ setSelectedEventId, dlqEvents, handleReplayEvent, handleBulkReplay, canBulkReplay, endpoints = [], canAutoReplay = false, onConfigurePolicies }) {
  const enabledEndpoints = new Set(canAutoReplay ? endpoints.filter(endpoint => readSandboxAutoReplay(endpoint).enabled).map(endpoint => endpoint.id) : []);
  const activeCount = endpoints.filter(endpoint => endpoint.status !== "Paused" && enabledEndpoints.has(endpoint.id)).length;
  return (
            <div className="space-y-4">
              <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-sm font-semibold text-zinc-100">
                    Dead Letter Queue & Outage Recovery ({dlqEvents.length})
                  </h2>
                  <span className="mt-1 inline-block rounded bg-indigo-500/15 px-2 py-0.5 font-mono text-[10px] text-indigo-300">
                    Auto-Replay Active on {activeCount}/{endpoints.length} Destinations
                  </span>
                  <p className="mt-1 text-xs text-zinc-400">
                    Test destinations with Auto-Replay enabled recover when their simulated trigger runs. Otherwise, events wait for manual replay.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                {onConfigurePolicies && <button type="button" onClick={onConfigurePolicies}
                  className="rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs text-zinc-200 hover:bg-zinc-800">
                  Configure Policies
                </button>}
                <button
                  type="button"
                  onClick={handleBulkReplay}
                  disabled={!canBulkReplay || dlqEvents.length === 0}
                  title={canBulkReplay ? undefined : "Available on Flex and Team"}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 text-xs font-medium text-white cursor-pointer"
                >
                  <RotateCcw className="w-3.5 h-3.5" />
                  Bulk Replay All ({dlqEvents.length})
                </button>
                </div>
              </div>

              <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500 bg-[#0c0c0e]">
                      <th className="py-2.5 px-4">State</th>
                      <th className="py-2.5 px-4">Event ID & Type</th>
                      <th className="py-2.5 px-4">Destination</th>
                      <th className="py-2.5 px-4">Failure Reason</th>
                      <th className="py-2.5 px-4 text-right">Recovery</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-800/70 text-xs">
                    {dlqEvents.map((ev) => (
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
                        <td className="py-3 px-4 text-zinc-300"><div>{ev.destinationName}</div>
                          <AutoReplayBadge enabled={enabledEndpoints.has(ev.destinationId)} paused={endpoints.find(endpoint => endpoint.id === ev.destinationId)?.status === "Paused"} />
                        </td>
                        <td className="py-3 px-4 text-zinc-400">
                          {ev.attempts[ev.attempts.length - 1]?.note}
                        </td>
                        <td className="py-3 px-4 text-right">
                          <button
                            type="button"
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
                    ))}
                    {dlqEvents.length === 0 && (
                      <tr>
                        <td colSpan={5} className="py-12 text-center text-zinc-500">
                          Dead Letter Queue is empty — all accepted events have been delivered.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          );
}
