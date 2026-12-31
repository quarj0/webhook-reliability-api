/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';
import { DashboardDate } from "../dashboard-date";

import { ApiKeysSection } from './api-keys-section';
import { useEffect, useState } from 'react';
import { parseDeliverySecurityPosture } from '@/lib/delivery-security-posture';
import { ManagementTokens } from "./management-tokens";
import { LiveKeys, liveRequest, useLiveInventory } from './live-dashboard-api';
import { LiveAccountMfa } from './live-account-mfa';

export function SecuritySection({
  live, authenticated, scope, activeProjectId, activeEnvironment, apiKeys, setApiKeys,
  mfaEnabled, setMfaEnabled, authProvider,
}) {
  return (
                  <div className="space-y-6">
                    {live ? (
                      <><LiveKeys key={scope} projectId={activeProjectId} /><ManagementTokens key={"tokens"+scope} /></>
                    ) : (
                      <ApiKeysSection
                        key={scope}
                        environment={activeEnvironment}
                        projectId={activeProjectId}
                        apiKeys={apiKeys}
                        setApiKeys={setApiKeys}
                      />
                    )}

                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                      <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3 text-xs">
                        <h3 className="text-sm font-semibold text-zinc-100">
                          Authentication & MFA
                        </h3>
                        {authenticated ? <LiveAccountMfa /> : (
                        <div className="flex items-center justify-between py-2 border-b border-zinc-800/70">
                          <span className="text-zinc-300">
                            TOTP Authenticator App
                          </span>
                          <button
                            onClick={() => setMfaEnabled((v) => !v)}
                            className={`px-2.5 py-1 rounded font-mono cursor-pointer ${
                              !live && mfaEnabled
                                ? "bg-emerald-500/15 text-emerald-300"
                                : "bg-zinc-800 text-zinc-400"
                            }`}
                          >
                            {mfaEnabled ? "Enabled" : "Disabled"}
                          </button>
                        </div>
                        )}
                        <div className="flex items-center justify-between py-2">
                          <span className="text-zinc-300">
                            {live ? "Signed in with" : "Passwordless Email & Google OAuth"}
                          </span>
                          <span className="font-mono text-emerald-400">
                            {live ? (authProvider && !["—", "Unknown"].includes(authProvider)
                              ? authProvider : "Not recorded for this session") : "Active"}
                          </span>
                        </div>
                      </div>

                      <DeliverySecurityCard key={scope + ":" + activeProjectId + ":" + live + ":" + authenticated} projectId={activeProjectId} live={live} authenticated={authenticated} />
                    </div>
                  </div>
  );
}

// Preview project IDs cannot be used for production reads. Select from the
// authenticated inventory and keep the scope visible inside the policy card.
export function ProjectHardening({testing, selected, setSelected}: {testing: boolean; selected: string; setSelected: (id: string) => void}) {
  const inventory = useLiveInventory(!testing);
  const projects = inventory.projects;
  const project = projects.find(item => item.id === selected) ?? projects[0];
  const scope = inventory.status === "loading" ? <p role="status">Loading production projects…</p>
    : inventory.error ? <p role="alert">Projects unavailable. <button type="button" className="underline" onClick={inventory.refresh}>Retry</button></p>
    : !project ? <p>No production projects available.</p>
    : <label className="block space-y-1 text-zinc-400">Production project
        <select aria-label="Production project" className="block w-full rounded-lg border border-zinc-800 bg-[#09090b] p-2 text-zinc-100"
          value={project.id} onChange={event => setSelected(event.target.value)}>
          {projects.map(item => <option key={item.id} value={item.id}>{item.accountName} / {item.name}</option>)}
        </select>
      </label>;
  return <DeliverySecurityCard key={project?.id ?? "empty"} projectId={project?.id ?? null}
    live={!testing} authenticated scopeControl={testing ? null : scope} />;
}

export function DeliverySecurityCard({ projectId, live, authenticated, scopeControl }: { projectId: string | null; live: boolean; authenticated: boolean; scopeControl?: React.ReactNode }) {
  const [state, setState] = useState(null);
  const [loading, setLoading] = useState(Boolean(live && authenticated && projectId));
  useEffect(() => {
    if (!live || !authenticated || !projectId) return;
    const controller = new AbortController();
    let active = true;
    liveRequest('/api/dashboard/live?section=security-posture&project=' + encodeURIComponent(projectId), { signal: controller.signal })
      .then(value => { if (active) setState(parseDeliverySecurityPosture(value, projectId)); })
      .catch(() => { if (active) setState(null); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; controller.abort(); };
  }, [projectId, live, authenticated]);
  // Expire the recent-only claim even when a dashboard is left open.
  useEffect(() => {
    if (!state?.observed_at) return;
    const timer = setTimeout(() => setState(value => value?.observed_at === state.observed_at
      ? { ...value, observed_at: null, runtime_verification: 'not_attested' } : value),
      Math.max(0, Date.parse(state.observed_at) + 930_000 - Date.now()));
    return () => clearTimeout(timer);
  }, [state]);
  const status = !live || !authenticated ? 'Simulation only' : loading ? 'Checking…' : state ? 'Required policy' : 'Unavailable';
  return (
    <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3 text-xs" data-testid="delivery-security-posture">
      <h3 className="text-sm font-semibold text-zinc-100">Delivery Network Hardening</h3>
      {scopeControl}
      {['SSRF & Private-Network Blocklist', 'Sensitive Header & Secret Redaction'].map(label => (
        <div key={label} className="flex items-center justify-between gap-3 py-2 border-b border-zinc-800/70">
          <span className="text-zinc-300">{label}</span>
          <span className="font-mono text-zinc-400 whitespace-nowrap">{status}</span>
        </div>
      ))}
      {!live || !authenticated ? <p className="text-zinc-400">Testing does not make live receiver network requests.</p>
        : state?.runtime_verification === 'recent_worker_observation' ? <p className="text-zinc-400">Last checked: <DashboardDate value={state.observed_at}/>. Delivery service passed its network safety checks. Applies only to the service checked.</p>
        : state ? <p className="text-zinc-400">No recent network safety check is available. Required platform policies still apply.</p>
        : projectId && !loading ? <p className="text-zinc-400">Project security status could not be verified. No protection settings can be changed here.</p> : null}
    </div>
  );
}
