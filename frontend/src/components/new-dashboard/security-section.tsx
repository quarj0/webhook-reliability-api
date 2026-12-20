"use client";

import { useEffect, useState, type Dispatch, type SetStateAction } from "react";
import { ApiKeysSection } from "./api-keys-section";
import { LiveKeys, liveRequest } from "./live-dashboard-api";

type CardStatus = "loading" | "unknown" | "enabled" | "disabled";
type PostureStatus = "loading" | "unknown" | "required";
const card = "p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3 text-xs";
const row = "flex items-center justify-between gap-3 py-2";
const pill = "shrink-0 rounded bg-zinc-800 px-2.5 py-1 font-mono text-zinc-300";

function AuthenticationCard({ authenticated, onOpenAccount }: { authenticated: boolean; onOpenAccount: () => void }) {
  const [status, setStatus] = useState<CardStatus>(authenticated ? "loading" : "unknown");
  useEffect(() => {
    if (!authenticated) return;
    const controller = new AbortController();
    liveRequest("/api/account/authenticator", { signal: controller.signal })
      .then(data => {
        if (!controller.signal.aborted) setStatus(data?.enabled === true ? "enabled" : data?.enabled === false ? "disabled" : "unknown");
      })
      .catch(() => { if (!controller.signal.aborted) setStatus("unknown"); });
    return () => controller.abort();
  }, [authenticated]);
  const label = !authenticated ? "Preview only" : { loading: "Loading", unknown: "Not reported", enabled: "Enabled", disabled: "Disabled" }[status];
  return (
    <div className={card}>
      <h3 className="text-sm font-semibold text-zinc-100">Authentication &amp; MFA</h3>
      <div className={row + " border-b border-zinc-800/70"}>
        <span className="text-zinc-300">TOTP Authenticator App</span>
        <span className={pill}>{label}</span>
      </div>
      <div className={row}>
        <span className="text-zinc-300">Passwordless Email &amp; Google OAuth</span>
        <span className="text-right text-zinc-400">Environment-dependent</span>
      </div>
      <p className="text-zinc-400">Authentication and recovery settings apply to your account, not individual projects or environments.</p>
      {authenticated && <button type="button" className="text-indigo-300 hover:text-indigo-100" onClick={onOpenAccount}>Manage account security</button>}
    </div>
  );
}

function DeliverySecurityCard({ live, projectId }: { live: boolean; projectId: string }) {
  const [status, setStatus] = useState<PostureStatus>(live ? "loading" : "unknown");
  useEffect(() => {
    if (!live || !projectId) return;
    const controller = new AbortController();
    liveRequest("/api/dashboard/live?" + new URLSearchParams({section:"security-posture",project:projectId}), { signal: controller.signal })
      .then(data => {
        const valid = data?.project_id === projectId && data?.environment === "production" &&
          data?.policy_version === 1 && data?.public_destination_policy === "required" &&
          data?.diagnostic_redaction_policy === "required" && data?.runtime_verification === "not_attested";
        if (!controller.signal.aborted) setStatus(valid ? "required" : "unknown");
      })
      .catch(() => { if (!controller.signal.aborted) setStatus("unknown"); });
    return () => controller.abort();
  }, [live, projectId]);
  const label = !live ? "Simulation only" : status === "required" ? "Required policy" : status === "loading" ? "Loading" : "Not reported";
  return (
    <div className={card}>
      <h3 className="text-sm font-semibold text-zinc-100">Delivery Network Hardening</h3>
      <div className={row + " border-b border-zinc-800/70"}>
        <span className="text-zinc-300">SSRF &amp; Private-Network Blocklist</span>
        <span className={pill}>{label}</span>
      </div>
      <div className={row}>
        <span className="text-zinc-300">Sensitive Header &amp; Secret Redaction</span>
        <span className={pill}>{label}</span>
      </div>
      <p className="text-zinc-400">{live ? (status === "required"
        ? "Platform policies cannot be disabled per project. Runtime enforcement has not been independently verified here. Redaction applies to delivery diagnostics."
        : "Live policy status is not available yet. These are not project-level switches.")
        : "Testing preview does not exercise the delivery network. These are not project-level switches."}</p>
    </div>
  );
}

type Props = Parameters<typeof ApiKeysSection>[0];
export function SecuritySection({
  live, authenticated, scope, activeProjectId, activeEnvironment, apiKeys, setApiKeys, onOpenAccount,
}: {
  live: boolean; authenticated: boolean; scope: string; activeProjectId: string;
  activeEnvironment: Props["environment"]; apiKeys: Props["apiKeys"];
  setApiKeys: Dispatch<SetStateAction<Props["apiKeys"]>>; onOpenAccount: () => void;
}) {
  return (
    <div className="space-y-6">
      {live ? <LiveKeys key={scope} projectId={activeProjectId} initial={undefined} /> :
        <ApiKeysSection key={scope} environment={activeEnvironment} projectId={activeProjectId} apiKeys={apiKeys} setApiKeys={setApiKeys} />}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <AuthenticationCard key={String(authenticated)} authenticated={authenticated} onOpenAccount={onOpenAccount} />
        <DeliverySecurityCard key={scope} live={live} projectId={activeProjectId} />
      </div>
    </div>
  );
}
