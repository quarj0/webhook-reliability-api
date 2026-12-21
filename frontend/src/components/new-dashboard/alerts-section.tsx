/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { AlertChannels } from './alert-channels';
import { StatusPill } from './ui-primitives';

export function AlertsSection({
  issues, setIssues, triggerToast, scope, alertChannels, setAlertChannels, activeEnvironment, currentPlanId,
}) {
  return (
                  <div className="space-y-6">
                    <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
                      <div className="p-4 border-b border-zinc-800/90 flex items-center justify-between">
                        <div>
                          <h2 className="text-sm font-semibold text-zinc-100">
                            Active Delivery Failure Issues
                          </h2>
                          <p className="text-xs text-zinc-400 mt-0.5">
                            Automated incident grouping with recovery
                            notifications when endpoints stabilize
                          </p>
                        </div>
                      </div>
                      <div className="divide-y divide-zinc-800/70">
                        {issues.map((iss) => (
                          <div
                            key={iss.id}
                            className="p-4 flex flex-wrap items-center justify-between gap-4 text-xs"
                          >
                            <div className="space-y-1">
                              <div className="flex items-center gap-2">
                                <StatusPill status={iss.status} />
                                <span className="font-semibold text-zinc-100">
                                  {iss.destinationName}
                                </span>
                                <span className="font-mono text-zinc-500">
                                  • {iss.firstSeen}
                                </span>
                              </div>
                              <p className="text-zinc-400">{iss.summary}</p>
                            </div>
                            <button
                              onClick={() => {
                                setIssues((prev) =>
                                  prev.map((item) =>
                                    item.id === iss.id
                                      ? { ...item, muted: !item.muted }
                                      : item,
                                  ),
                                );
                                triggerToast(
                                  "Issue Updated",
                                  `Toggled mute state for ${iss.destinationName}.`,
                                );
                              }}
                              className="px-3 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-zinc-200 cursor-pointer"
                            >
                              {iss.muted ? "Unmute Issue" : "Mute Alerts"}
                            </button>
                          </div>
                        ))}
                        {issues.length === 0 && (
                          <div className="py-10 text-center text-xs text-zinc-500">
                            No active failure issues detected in this
                            environment.
                          </div>
                        )}
                      </div>
                    </div>

                    {activeEnvironment === "Production" && <p role="status" className="rounded-lg border border-zinc-800 bg-[#111113] p-3 text-xs text-zinc-400">Notification configuration is not yet connected in Production. These controls remain read-only.</p>}
                    <AlertChannels
                      key={scope}
                      channels={alertChannels}
                      setChannels={setAlertChannels}
                      environment={activeEnvironment}
                      plan={currentPlanId}
                    />
                  </div>
  );
}
