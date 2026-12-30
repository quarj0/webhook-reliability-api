"use client";

import { accountSecurityRequest } from "./new-dashboard/account-security-request";
import { type FormEvent, useState } from "react";

export function AuthenticatorSettings({onCancel, onUpdated}: {
  onCancel: () => void;
  onUpdated: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [code, setCode] = useState("");
  const [feedback, setFeedback] = useState("");

  async function disable(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setFeedback("");
    try {
      const result = await accountSecurityRequest<{success: boolean}>("/api/auth/mfa/settings", {
        action: "disable", code: code.trim(),
      });
      if (result.success !== true) throw new Error("Could not disable two-step verification.");
      onUpdated();
    } catch (error) {
      setFeedback(error instanceof Error ? error.message : "The security service is unavailable.");
    } finally {
      setBusy(false);
      setCode("");
    }
  }

  return (
    <form className="space-y-3" onSubmit={disable}>
      <label className="block space-y-1 text-zinc-300">
        <span>Current authenticator or recovery code</span>
        <input type="password" required minLength={6} maxLength={32} autoComplete="one-time-code"
          className="block w-full rounded-lg border border-zinc-700 bg-[#09090b] px-3 py-2 text-zinc-100"
          disabled={busy} value={code} onChange={event => setCode(event.target.value)} />
      </label>
      <p className="text-zinc-400">Turning off your authenticator revokes recovery codes and signs out other sessions.</p>
      {feedback && <p role="alert" className="text-rose-300">{feedback}</p>}
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={busy} className="rounded-lg bg-rose-600 px-3 py-2 font-semibold text-white disabled:opacity-50">
          {busy ? "Verifying…" : "Confirm turn off"}
        </button>
        <button type="button" disabled={busy} className="rounded-lg border border-zinc-700 px-3 py-2 text-zinc-100" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}
