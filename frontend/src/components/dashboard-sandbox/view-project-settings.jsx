import { useState } from "react";
import { DashboardRouteTabs, dashboardProjectSettingsTabs } from "../dashboard-route-tabs";
import { DashboardTelemetryMetrics } from "../dashboard-telemetry";

export function SandboxProjectSettings({
  project, team, metrics, apiKeysPanel, onRename, onOpenWorkspace, recovery,
  onUpdateRecovery, canConfigureRecovery, initialTab = "general",
}) {
  const [tab, setTab] = useState(initialTab);
  const [name, setName] = useState(project.name);
  return <div className="space-y-4">
    <DashboardRouteTabs label="Project settings" active={tab} items={dashboardProjectSettingsTabs} onChange={setTab} />
    {tab === "general" && <section className="hs-reference-settings-card space-y-3">
      <h2>General</h2>
      <p>Changes here apply only to this Test Mode project.</p>
      <form className="flex flex-wrap items-end gap-2" onSubmit={event => { event.preventDefault(); if (name.trim()) onRename(name.trim()); }}>
        <label className="grid gap-1 text-xs">Project name<input value={name} onChange={event => setName(event.target.value)} required maxLength={120} /></label>
        <button className="rounded-lg bg-indigo-600 px-3 py-2 text-xs text-white" type="submit" disabled={!name.trim() || name.trim() === project.name}>Save changes</button>
      </form>
      <p>Project slug: <code>{project.slug}</code></p>
    </section>}
    {tab === "access" && <section className="hs-reference-settings-card space-y-2">
      <h2>Access</h2>
      <ul className="space-y-1 text-xs">{team.map(member => <li key={member.id}>{member.email} · {member.role} · {member.status}</li>)}</ul>
      <button className="text-xs text-indigo-300" type="button" onClick={onOpenWorkspace}>Workspace team settings →</button>
    </section>}
    {tab === "usage" && <section className="space-y-3">
      <h2 className="text-sm font-semibold">Usage</h2>
      <DashboardTelemetryMetrics metrics={[
        { value: metrics.accepted.toLocaleString(), detail: "Simulated accepted events" },
        { value: metrics.success, detail: "Simulated delivery success" },
        { value: metrics.p95, detail: "Simulated latency" },
        { value: metrics.pendingOrFailed.toLocaleString(), detail: "Simulated outcome totals" },
      ]} />
    </section>}
    {tab === "keys" && apiKeysPanel}
    {tab === "recovery" && <section className="hs-reference-settings-card space-y-3">
      <h2>Recovery</h2>
      <p>{canConfigureRecovery ? "Saves a mock recovery preference. No background recovery job or live webhook runs." : "Recovery controls require a Flex or Team plan."}</p>
      <label className="flex items-center gap-2 text-xs">
        <input type="checkbox" checked={recovery} disabled={!canConfigureRecovery}
          onChange={event => onUpdateRecovery(event.target.checked)} />
        Enable simulated recovery
      </label>
    </section>}
  </div>;
}
