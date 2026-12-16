import { useState } from "react";
import { DashboardRouteTabs, dashboardAccountTabs } from "../dashboard-route-tabs";
import { DashboardUnavailableAccountControls, DashboardUnavailableSecurityControls } from "../dashboard-reference-states";

export function SandboxAccount({ mfaEnabled, setMfaEnabled, controlTokens, setControlTokens, triggerToast }) {
  const [tab, setTab] = useState("general");
  const [name, setName] = useState("");
  return <div className="space-y-4">
    <DashboardRouteTabs label="Account settings tabs" items={dashboardAccountTabs} active={tab} onChange={setTab} />
    {tab === "general" && <>
      <section className="hs-reference-settings-card">
        <h2>Profile and access</h2>
        <p>Demo account · demo@example.test</p>
        <p>Changes here do not affect your signed-in Hookstride account.</p>
      </section>
      <DashboardUnavailableAccountControls />
    </>}
    {tab === "security" && <>
      <section className="hs-reference-settings-card space-y-2">
        <h2>Authenticator app</h2>
        <p>Simulated TOTP state. Your real login is unchanged.</p>
        <button type="button" role="switch" aria-checked={mfaEnabled} aria-label="Simulated authenticator app"
          className="rounded-lg bg-indigo-600 px-3 py-2 text-xs text-white"
          onClick={() => { setMfaEnabled(value => !value); triggerToast("Authenticator preference saved", "Only Test Mode was changed."); }}>
          {mfaEnabled ? "On" : "Off"}
        </button>
      </section>
      <DashboardUnavailableSecurityControls />
    </>}
    {tab === "tokens" && <section className="hs-reference-settings-card space-y-3">
      <h2>Control tokens</h2>
      <p>These tokens are simulated identifiers. They cannot authenticate any request.</p>
      <form className="flex flex-wrap items-end gap-2" onSubmit={event => {
        event.preventDefault();
        const label = name.trim();
        if (!label) return;
        const id = crypto.randomUUID();
        setControlTokens(rows => [{ id, label }, ...rows].slice(0, 100));
        triggerToast("Test token created", "No real credentials were issued.");
        setName("");
      }}>
        <label className="grid gap-1 text-xs">Token name<input value={name} onChange={event => setName(event.target.value)} required maxLength={80} /></label>
        <button className="rounded-lg bg-indigo-600 px-3 py-2 text-xs text-white" type="submit">Create token</button>
      </form>
      {controlTokens.length === 0 ? <p>No test control tokens.</p> : (
        <ul className="space-y-2">{controlTokens.map(token => <li className="flex flex-wrap items-center justify-between gap-2 text-xs" key={token.id}>
          <span>{token.label} · <code>test_{token.id.slice(0, 12)}</code></span>
          <button type="button" className="rounded border border-zinc-700 px-2 py-1" onClick={() => setControlTokens(rows => rows.filter(row => row.id !== token.id))}>Revoke {token.label}</button>
        </li>)}</ul>
      )}
    </section>}
  </div>;
}
