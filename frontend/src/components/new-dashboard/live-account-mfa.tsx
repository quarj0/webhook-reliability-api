"use client";

import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { BackupPasskeySettings } from "@/components/backup-passkey-settings";
import { AuthenticatorSettings } from "@/components/authenticator-settings";
import { OneTimeSecretModal } from "@/components/one-time-secret-modal";
import { DashboardMfaEnrollment } from "./dashboard-mfa-enrollment";
import { accountSecurityRequest } from "./account-security-request";

type Status = { enabled: boolean; can_enable?: boolean; can_disable: boolean; can_rotate?: boolean };
const endpoint = "/api/account/authenticator";
const button = "rounded-lg border border-zinc-700 px-3 py-2 text-xs text-zinc-100 hover:bg-zinc-800 disabled:opacity-50";

export function LiveAccountMfa({ onSessionChanged, showBackupPasskeys = false }: {
  onSessionChanged?: () => void;
  showBackupPasskeys?: boolean;
} = {}) {
  const label = useId();
  const flight = useRef(false);
  const [status, setStatus] = useState<Status | null>(null);
  const [version, setVersion] = useState(0);
  const [error, setError] = useState("");
  const [rotating, setRotating] = useState(false);
  const [disabling, setDisabling] = useState(false);
  const [enrolling, setEnrolling] = useState(false);
  const [enrollmentCodes, setEnrollmentCodes] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [factor, setFactor] = useState("");
  const [rotationError, setRotationError] = useState("");
  const [codes, setCodes] = useState<string[]>([]);
  const [notice, setNotice] = useState("");

  function refresh() {
    setStatus(null);
    setError("");
    setVersion(v => v + 1);
  }

  useEffect(() => {
    const controller = new AbortController();
    accountSecurityRequest<Status>(endpoint, undefined, controller.signal)
      .then(value => {
        if (typeof value.enabled !== "boolean") throw new Error("Authenticator settings are unavailable.");
        if (!controller.signal.aborted) setStatus(value);
      })
      .catch((err: Error) => {
        if (!controller.signal.aborted) setError(err.message || "Authenticator settings are unavailable.");
      });
    return () => controller.abort();
  }, [version]);

  async function rotate(event: FormEvent) {
    event.preventDefault();
    if (flight.current || status?.enabled !== true || status.can_rotate !== true) return;
    flight.current = true;
    setBusy(true);
    setRotationError("");
    try {
      const result = await accountSecurityRequest<{ recovery_codes?: string[] }>(
        endpoint + "/recovery-codes", { code: factor.trim() },
      );
      if (!Array.isArray(result.recovery_codes) || !result.recovery_codes.length) {
        throw new Error("No recovery codes were returned.");
      }
      setCodes(result.recovery_codes);
      setRotating(false);
    } catch (err) {
      setRotationError(err instanceof Error ? err.message : "Could not rotate recovery codes.");
    } finally {
      setFactor("");
      flight.current = false;
      setBusy(false);
    }
  }

  if (!status) return error
    ? <p role="status" className="text-zinc-400">{error} <button className="underline" onClick={refresh}>Retry</button></p>
    : <p role="status" className="text-zinc-400">Loading authenticator settings…</p>;

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-2 py-2 border-b border-zinc-800/70">
        <span className="text-zinc-300">TOTP Authenticator App</span>
        <button type="button" data-testid="totp-status"
          disabled={rotating || disabling || (status.enabled ? status.can_disable !== true : status.can_enable !== true)}
          aria-label={status.enabled ? "Disable TOTP Authenticator App" : "Enable TOTP Authenticator App"}
          onClick={() => {
            setNotice("");
            if (status.enabled) setDisabling(true);
            else setEnrolling(true);
          }}
          className={`px-2.5 py-1 rounded font-mono enabled:cursor-pointer disabled:opacity-60 focus-visible:outline-indigo-300 ${status.enabled ? "bg-emerald-500/15 text-emerald-300" : "bg-zinc-800 text-zinc-300"}`}>
          {status.enabled ? (status.can_disable ? "Disable" : "Enabled") : (status.can_enable ? "Enable" : "Disabled")}
        </button>
      </div>
      {disabling && status.enabled && status.can_disable === true &&
        <AuthenticatorSettings onCancel={() => setDisabling(false)}
          onUpdated={() => {setDisabling(false); setNotice("Two-step verification is off."); refresh(); onSessionChanged?.();}} />}
      {enrolling && <DashboardMfaEnrollment onCancel={()=>setEnrolling(false)} onCompleted={nextCodes=>{
        setEnrolling(false);
        if (nextCodes.length) setEnrollmentCodes(nextCodes);
        else {
          setNotice("Two-step verification was enabled, but no recovery codes were returned. Check your settings before signing out.");
          refresh();onSessionChanged?.();
        }
      }} />}
      {enrollmentCodes.length > 0 && <OneTimeSecretModal secret={enrollmentCodes.join("\n")} title="Save your recovery codes"
        description="These single-use codes are shown only once. Save them before continuing."
        copyLabel="Copy codes" onDone={()=>{
          setEnrollmentCodes([]);setNotice("Two-step verification is enabled.");refresh();onSessionChanged?.();
        }} />}
      {!status.enabled && status.can_enable !== true &&
        <p className="text-zinc-400">Authenticator setup is unavailable on this server.</p>}
      {status.enabled && status.can_rotate === true && !disabling && !rotating && (
        <button className={button} type="button" onClick={() => {setRotating(true); setNotice("");}}>Rotate recovery codes</button>
      )}
      {rotating && (
        <form onSubmit={rotate} className="space-y-2">
          <p className="text-zinc-400">This replaces all existing recovery codes. Confirm with a current authenticator or recovery code.</p>
          <label htmlFor={label} className="block text-zinc-300">Current authenticator or recovery code</label>
          <input id={label} type="password" value={factor} onChange={event => setFactor(event.target.value)}
            required minLength={6} maxLength={32} autoComplete="one-time-code" disabled={busy}
            className="w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-zinc-100" />
          <div className="flex flex-wrap gap-2">
            <button className={button} type="submit" disabled={busy}>Confirm rotation</button>
            <button className={button} type="button" disabled={busy} onClick={() => {
              setRotating(false); setFactor(""); setRotationError("");
            }}>Cancel</button>
          </div>
          {rotationError && <p role="alert" className="text-zinc-300">{rotationError}</p>}
        </form>
      )}
      {showBackupPasskeys && status.enabled && <BackupPasskeySettings />}
      {notice && <p role="status" className="text-zinc-300">{notice}</p>}
      {codes.length > 0 && <OneTimeSecretModal secret={codes.join("\n")} title="Save your new recovery codes"
        description="These codes are shown once. Your previous recovery codes no longer work."
        copyLabel="Copy codes" onDone={() => { setCodes([]); setNotice("Recovery codes rotated."); }} />}
    </div>
  );
}
