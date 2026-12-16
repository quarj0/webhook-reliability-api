import { useState } from "react";
import { dashboardAlertTabs } from "../dashboard-alert-tabs";
import { DashboardRouteTabs } from "../dashboard-route-tabs";

import { StatusPill } from "./primitives";

export function SandboxAlerts({ issues, setIssues, triggerToast, alertActivity = [], onSimulateAlert }) {
  const [activeTab, setActiveTab] = useState("settings");
  const muted = activeTab === "muted";
  const visibleIssues = issues.filter(issue => Boolean(issue.muted) === muted);

  return (
            <div className="space-y-6">
              <DashboardRouteTabs label="Alert sections" active={activeTab} items={dashboardAlertTabs} onChange={setActiveTab} />
              {activeTab !== "activity" && (
              <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
                <div className="p-4 border-b border-zinc-800/90 flex items-center justify-between">
                  <div>
                    <h2 className="text-sm font-semibold text-zinc-100">{muted ? "Muted issues" : "Active Delivery Failure Issues"}</h2>
                    <p className="text-xs text-zinc-400 mt-0.5">
                      {muted ? "Muted issues do not raise simulated alerts." : "Review and mute issues in this sandbox."}
                    </p>
                  </div>
                </div>
                <div className="divide-y divide-zinc-800/70">
                  {!visibleIssues.length && <p className="p-4 text-xs text-zinc-400">
                    {muted ? "No muted issues in this project." : "No simulated delivery issues."}
                  </p>}
                  {visibleIssues.map((iss) => (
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
                          triggerToast(iss.muted ? 'Test issue unmuted' : 'Test issue muted', iss.destinationName);
                        }}
                        className="px-3 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 text-zinc-200 cursor-pointer"
                      >
                        {iss.muted ? 'Unmute Issue' : 'Mute Alerts'}
                      </button>
                    </div>
                  ))}
                </div>
              </div>
              )}
              {activeTab === "settings" && (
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
                      type="button"
                      disabled={!onSimulateAlert}
                      onClick={() => {
                        onSimulateAlert({
                          id: crypto.randomUUID(),
                          channel: ch.name,
                          destination: ch.target,
                          createdAt: new Date().toISOString(),
                        });
                        setActiveTab('activity');
                        triggerToast('Test notification simulated', 'No real notification was sent.');
                      }}
                      className="text-xs text-indigo-400 hover:text-indigo-300 disabled:opacity-50"
                    >
                      Simulate test notification
                    </button>
                  </div>
                ))}
              </div>
              )}
              {activeTab === "activity" && (
              <section className="space-y-3 rounded-xl border border-zinc-800/90 bg-[#111113] p-4">
                <div>
                  <h2 className="text-sm font-semibold text-zinc-100">Test notification activity</h2>
                  <p className="mt-1 text-xs text-zinc-400">No real notifications are sent in Test Mode.</p>
                </div>
                {alertActivity.length ? (
                  <ul aria-label="Simulated notification activity" className="divide-y divide-zinc-800">
                    {alertActivity.map(activity => (
                      <li key={activity.id} className="break-words py-3 text-xs text-zinc-300">
                        <p>{activity.channel} · Simulated</p>
                        <p className="text-zinc-400">{activity.destination} · <time dateTime={activity.createdAt}>
                          {new Date(activity.createdAt).toLocaleString()}
                        </time></p>
                      </li>
                    ))}
                  </ul>
                ) : <p className="text-xs text-zinc-400">No simulated notification activity yet.</p>}
              </section>
              )}
            </div>
          );
}
