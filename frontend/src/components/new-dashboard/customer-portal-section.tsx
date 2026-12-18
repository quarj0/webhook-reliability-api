/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { Layers, Send } from 'lucide-react';
import { FeaturePendingNotice } from './ui-primitives';

export function CustomerPortalSection({
  activeEnvironment, setSelectedEventId, setRevealedSecrets, setActiveEnvironment,
  triggerToast, handleProbeEndpointReadiness, probingRoute, isSandboxEnv,
  portalMerchantUrl, portalSubscribedEvents, setPortalTestReceipt, portalTestReceipt,
  setPortalMerchantUrl, setPortalSubscribedEvents,
}) {
  return (
                  <div className="space-y-4">
                    {activeEnvironment === "Production" ? (
                      <div className="rounded-2xl bg-[#111113] border border-amber-500/35 p-8 sm:p-10 text-center max-w-2xl mx-auto my-6 space-y-4">
                        <div className="w-12 h-12 rounded-2xl bg-amber-500/15 border border-amber-500/30 flex items-center justify-center mx-auto text-amber-300">
                          <Layers className="w-6 h-6" />
                        </div>
                        <div className="space-y-1.5">
                          <span className="px-2.5 py-0.5 rounded-full bg-amber-500/12 border border-amber-500/30 font-mono text-[11px] text-amber-300">
                            Unavailable in Production
                          </span>
                          <h3 className="text-base sm:text-lg font-semibold text-zinc-100">
                            Customer-Facing Webhook Portal is currently
                            unavailable.
                          </h3>
                          <p className="text-xs sm:text-sm text-zinc-400 leading-relaxed max-w-lg mx-auto">
                            White-label portal session currently unavailable.
                            Switch to the Testing sandbox to preview the
                            merchant portal
                          </p>
                        </div>
                        <div className="pt-2 flex flex-wrap items-center justify-center gap-3">
                          <button
                            type="button"
                            onClick={() => {
                              setSelectedEventId(null);
                              setRevealedSecrets({});
                              setActiveEnvironment("Testing");
                              triggerToast(
                                "Switched to Testing",
                                "Customer Webhook Portal sandbox preview is now unlocked.",
                              );
                            }}
                            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white cursor-pointer"
                          >
                            Switch to Testing Sandbox
                          </button>
                        </div>
                      </div>
                    ) : (
                      <>
                        <FeaturePendingNotice
                          title="Embeddable White-Label Customer Webhook Portal"
                          endpointContract="POST /api/control/projects/{projectId}/portal-sessions"
                          description="Preview and test the white-label customer portal experience below. Programmatic portal session tokens will activate once the endpoint is merged."
                          onProbeEndpoint={() =>
                            handleProbeEndpointReadiness(
                              "/api/control/projects/{projectId}/portal-sessions",
                            )
                          }
                          probing={probingRoute}
                        />

                        <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4 text-xs">
                          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 pb-3">
                            <div>
                              <span className="text-[11px] font-mono uppercase text-zinc-500">
                                Interactive White-Label Sandbox
                              </span>
                              <h3 className="text-sm font-semibold text-zinc-100">
                                Merchant Webhook Settings (Customer View)
                              </h3>
                            </div>
                            <button
                              onClick={() => {
                                if (!isSandboxEnv) return;
                                let url;
                                try {
                                  url = new URL(portalMerchantUrl);
                                  if (
                                    url.protocol !== "https:" ||
                                    url.username ||
                                    url.password
                                  )
                                    throw Error();
                                } catch {
                                  triggerToast(
                                    "Invalid merchant URL",
                                    "Enter a valid HTTPS receiver URL.",
                                  );
                                  return;
                                }
                                const eventType = Object.keys(
                                  portalSubscribedEvents,
                                ).find((type) => portalSubscribedEvents[type]);
                                if (!eventType) {
                                  triggerToast(
                                    "No subscription",
                                    "Select at least one event type before testing.",
                                  );
                                  return;
                                }
                                setPortalTestReceipt({
                                  id: "portal_test_" + crypto.randomUUID(),
                                  eventType,
                                  receiver: url.toString(),
                                  timestamp: new Date().toISOString(),
                                  status: "Simulated",
                                });
                                triggerToast(
                                  "Customer test simulated",
                                  "A local portal test receipt was recorded. No network delivery was attempted.",
                                );
                              }}
                              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium cursor-pointer"
                            >
                              <Send className="w-3.5 h-3.5" />
                              Send Customer Test Event
                            </button>
                          </div>
                          {portalTestReceipt && (
                            <div
                              role="status"
                              className="rounded-lg border border-zinc-800 bg-[#09090b] p-3 space-y-1 break-all"
                            >
                              <p className="text-indigo-300 font-semibold">
                                Last customer test · Simulated
                              </p>
                              <p>
                                {portalTestReceipt.eventType} ·{" "}
                                {portalTestReceipt.timestamp}
                              </p>
                              <p className="font-mono text-zinc-400">
                                {portalTestReceipt.receiver}
                              </p>
                              <p className="text-zinc-500">
                                {portalTestReceipt.id} — no network delivery
                              </p>
                            </div>
                          )}

                          <div>
                            <label
                              htmlFor="portal-merchant-url"
                              className="text-zinc-400 block mb-1"
                            >
                              Merchant Receiving URL
                            </label>
                            <input
                              id="portal-merchant-url"
                              type="url"
                              value={portalMerchantUrl}
                              onChange={(e) =>
                                setPortalMerchantUrl(e.target.value)
                              }
                              className="w-full max-w-xl bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-200"
                            />
                          </div>

                          <div>
                            <span className="text-zinc-400 block mb-2">
                              Customer Event Type Subscriptions (Click to
                              toggle)
                            </span>
                            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-2.5">
                              {Object.entries(portalSubscribedEvents).map(
                                ([evtType, enabled]) => (
                                  <button
                                    key={evtType}
                                    type="button"
                                    onClick={() =>
                                      setPortalSubscribedEvents((prev) => ({
                                        ...prev,
                                        [evtType]: !prev[evtType],
                                      }))
                                    }
                                    className={`p-3 rounded-lg border text-left transition-colors cursor-pointer ${
                                      enabled
                                        ? "bg-indigo-500/12 border-indigo-500/40 text-zinc-100"
                                        : "bg-[#09090b] border-zinc-800 text-zinc-400"
                                    }`}
                                  >
                                    <div className="flex items-center justify-between">
                                      <span className="font-mono text-indigo-300">
                                        {evtType}
                                      </span>
                                      <span className="text-[10px] font-mono">
                                        {enabled ? "Subscribed" : "Off"}
                                      </span>
                                    </div>
                                  </button>
                                ),
                              )}
                            </div>
                          </div>
                        </div>
                      </>
                    )}
                  </div>
  );
}
