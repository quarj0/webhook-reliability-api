
import { StatusPill } from "./primitives";

export function SandboxAlerts({ issues, setIssues, triggerToast }) {
  return (
            <div className="space-y-6">
              <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
                <div className="p-4 border-b border-zinc-800/90 flex items-center justify-between">
                  <div>
                    <h2 className="text-sm font-semibold text-zinc-100">Active Delivery Failure Issues</h2>
                    <p className="text-xs text-zinc-400 mt-0.5">
                      Automated incident grouping with recovery notifications when endpoints stabilize
                    </p>
                  </div>
                </div>
                <div className="divide-y divide-zinc-800/70">
                  {issues.map((iss) => (
                    <div key={iss.id} className="p-4 flex flex-wrap items-center justify-between gap-4 text-xs">
                      <div className="space-y-1">
                        <div className="flex items-center gap-2">
                          <StatusPill status={iss.status} />
                          <span className="font-semibold text-zinc-100">{iss.destinationName}</span>
                          <span className="font-mono text-zinc-500">• {iss.firstSeen}</span>
                        </div>
                        <p className="text-zinc-400">{iss.summary}</p>
                      </div>
                      <button
                        onClick={() => {
                          setIssues((prev) =>
                            prev.map((item) =>
                              item.id === iss.id ? { ...item, muted: !item.muted } : item
                            )
                          );
                          triggerToast('Issue Updated', `Toggled mute state for ${iss.destinationName}.`);
                        }}
                        className="px-3 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-zinc-200 cursor-pointer"
                      >
                        {iss.muted ? 'Unmute Issue' : 'Mute Alerts'}
                      </button>
                    </div>
                  ))}
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                {[
                  { name: 'Email Failure & Recovery Alerts', target: 'ops@acme.example.test', status: 'Active' },
                  { name: 'Slack #webhook-alerts', target: '#webhook-alerts', status: 'Active' },
                  { name: 'Custom Operational Webhook', target: 'https://ops.acme.example.test/incidents', status: 'Active' },
                ].map((ch) => (
                  <div key={ch.name} className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-2.5">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold text-zinc-100">{ch.name}</span>
                      <StatusPill status={ch.status} />
                    </div>
                    <p className="font-mono text-[11px] text-zinc-400 truncate">{ch.target}</p>
                    <button
                      onClick={() =>
                        triggerToast('Test Alert Dispatched', `Sent verification notification to ${ch.target}.`)
                      }
                      className="text-xs text-indigo-400 hover:text-indigo-300 cursor-pointer"
                    >
                      Send test notification →
                    </button>
                  </div>
                ))}
              </div>
            </div>
          );
}
