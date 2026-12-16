import { DashboardDlqTable } from "../dashboard-dlq-table";
import { RotateCcw } from "lucide-react";
import { StatusPill } from "./primitives";
import { AutoReplayBadge, readSandboxAutoReplay } from "./view-destinations";

export function SandboxDlq({ setSelectedEventId, dlqEvents, handleReplayEvent, handleBulkReplay, canBulkReplay, endpoints = [], canAutoReplay = false, onConfigurePolicies }) {
  const enabledEndpoints = new Set(canAutoReplay ? endpoints.filter(endpoint => readSandboxAutoReplay(endpoint).enabled).map(endpoint => endpoint.id) : []);
  const activeCount = endpoints.filter(endpoint => endpoint.status !== "Paused" && enabledEndpoints.has(endpoint.id)).length;
  return (
            <div className="space-y-4">
              <div className="hs-recovery-policy-bar">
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
                  className="hs-dlq-configure">
                  Configure Policies
                </button>}
                <button
                  type="button"
                  onClick={handleBulkReplay}
                  disabled={!canBulkReplay || dlqEvents.length === 0}
                  title={canBulkReplay ? undefined : "Available on Flex and Team"}
                  className="hs-dlq-bulk"
                >
                  <RotateCcw className="w-3.5 h-3.5" />
                  Bulk Replay All ({dlqEvents.length})
                </button>
                </div>
              </div>

              <DashboardDlqTable
                empty="Dead Letter Queue is empty — all accepted events have been delivered."
                rows={dlqEvents.map(ev => ({
                  id: ev.id,
                  state: <StatusPill status={ev.status} />,
                  event: <button type="button" className="hs-dlq-event" onClick={event => { event.stopPropagation(); setSelectedEventId(ev.id); }}>
                    <code>{ev.id}</code><span>{ev.eventType}</span></button>,
                  destination: <><div>{ev.destinationName}</div><AutoReplayBadge enabled={enabledEndpoints.has(ev.destinationId)}
                    paused={endpoints.find(endpoint => endpoint.id === ev.destinationId)?.status === "Paused"} /></>,
                  failure: ev.attempts.at(-1)?.note,
                  recovery: <button type="button" className="hs-dlq-configure" onClick={event => { event.stopPropagation(); handleReplayEvent(ev.id); }}>Replay Now</button>,
                  onInspect: () => setSelectedEventId(ev.id),
                }))}
              />
            </div>
          );
}
