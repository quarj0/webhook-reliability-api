import { Send } from "lucide-react";
import { FeaturePendingNotice } from "./primitives";

export function SandboxPortal({ probingRoute, portalSubscribedEvents, setPortalSubscribedEvents, portalMerchantUrl, setPortalMerchantUrl, triggerToast, handleProbeEndpointReadiness }) {
  return (
            <div className="space-y-4">
              <FeaturePendingNotice
                title="Embeddable White-Label Customer Webhook Portal"
                endpointContract="POST /api/control/projects/{projectId}/portal-sessions"
                description="Preview and test the white-label customer portal experience below. Programmatic portal session tokens will activate once the endpoint is merged."
                onProbeEndpoint={() =>
                  handleProbeEndpointReadiness('/api/control/projects/{projectId}/portal-sessions')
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
                    onClick={() =>
                      triggerToast(
                        'Customer Test Event Sent',
                        `Dispatched sample event to ${portalMerchantUrl} using merchant signing secret.`
                      )
                    }
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium cursor-pointer"
                  >
                    <Send className="w-3.5 h-3.5" />
                    Send Customer Test Event
                  </button>
                </div>

                <div>
                  <label className="text-zinc-400 block mb-1">Merchant Receiving URL</label>
                  <input
                    type="url"
                    value={portalMerchantUrl}
                    onChange={(e) => setPortalMerchantUrl(e.target.value)}
                    className="w-full max-w-xl bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-200"
                  />
                </div>

                <div>
                  <span className="text-zinc-400 block mb-2">Customer Event Type Subscriptions (Click to toggle)</span>
                  <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-2.5">
                    {Object.entries(portalSubscribedEvents).map(([evtType, enabled]) => (
                      <button
                        key={evtType}
                        type="button"
                        onClick={() =>
                          setPortalSubscribedEvents((prev) => ({ ...prev, [evtType]: !prev[evtType] }))
                        }
                        className={`p-3 rounded-lg border text-left transition-colors cursor-pointer ${
                          enabled
                            ? 'bg-indigo-500/12 border-indigo-500/40 text-zinc-100'
                            : 'bg-[#09090b] border-zinc-800 text-zinc-400'
                        }`}
                      >
                        <div className="flex items-center justify-between">
                          <span className="font-mono text-indigo-300">{evtType}</span>
                          <span className="text-[10px] font-mono">
                            {enabled ? 'Subscribed' : 'Off'}
                          </span>
                        </div>
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          );
}
