"use client";

import { useId, useRef, useState, type FormEvent } from "react";
import { accountSecurityRequest } from "./account-security-request";

const input = "min-w-0 grow rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-zinc-100";
const button = "rounded-lg bg-indigo-600 px-3 py-2 font-medium text-white disabled:opacity-50";

export function LiveEmailChange({ enabled, currentEmail, onChanged }: {
  enabled: boolean;
  currentEmail: string;
  onChanged: () => void;
}) {
  const id = useId();
  const pendingAction = useRef(false);
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [pending, setPending] = useState<{ email: string; expiresAt: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!enabled || pendingAction.current) return;
    if (pending && pending.expiresAt <= Date.now()) {
      setFeedback("This verification code expired. Request a new code.");
      setPending(null);
      setCode("");
      return;
    }
    pendingAction.current = true;
    setBusy(true);
    setFeedback("");
    try {
      if (pending) {
        const result = await accountSecurityRequest<{ email?: string }>("/api/account/email-change/confirm", { code });
        if (result.email?.toLowerCase() !== pending.email.toLowerCase()) throw new Error("Could not confirm the new email. Reload to check your account.");
        setPending(null);
        setCode("");
        setEmail("");
        setFeedback("Your primary email changed. Other browser sessions were signed out.");
        onChanged();
      } else {
        const target = email.trim().toLowerCase();
        if (target === currentEmail.toLowerCase()) throw new Error("Enter a different email address.");
        const result = await accountSecurityRequest<{ pending_email?: string; expires_at?: string }>("/api/account/email-change", { email: target });
        const expiresAt = Date.parse(result.expires_at || "");
        if (result.pending_email?.toLowerCase() !== target || !Number.isFinite(expiresAt)) throw new Error("Could not confirm that a verification code was sent.");
        setPending({ email: result.pending_email, expiresAt });
      }
    } catch (error) {
      setFeedback(error instanceof Error ? error.message : "Could not update your email.");
    } finally {
      pendingAction.current = false;
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-2.5">
      {!enabled && <p className="text-zinc-400">Email changes require your authenticated account service.</p>}
      {pending ? (
        <>
          <p className="text-zinc-300">Enter the six-digit code sent to <strong className="break-all">{pending.email}</strong>.</p>
          <label className="block text-zinc-400" htmlFor={id}>Verification code</label>
          <div className="flex flex-wrap gap-2">
            <input className={input} id={id} autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}"
              maxLength={6} required disabled={busy || !enabled} value={code} onChange={e => setCode(e.target.value.replace(/\D/g, ""))} />
            <button type="submit" className={button} disabled={busy || !enabled}>Verify &amp; Switch</button>
            <button type="button" className="text-zinc-400 underline" disabled={busy} onClick={() => {
              setPending(null); setCode(""); setFeedback("");
            }}>Use a different address</button>
          </div>
        </>
      ) : (
        <>
          <label className="block text-zinc-400" htmlFor={id}>New Email Address</label>
          <div className="flex flex-wrap gap-2">
            <input className={input} id={id} type="email" autoComplete="email" maxLength={254} required
              disabled={busy || !enabled} value={email} placeholder="new-address@yourdomain.com" onChange={e => setEmail(e.target.value)} />
            <button type="submit" className={button} disabled={busy || !enabled}>Send Verification</button>
          </div>
          {enabled && <p className="text-zinc-400">Changing your account email requires a recent sign-in.</p>}
        </>
      )}
      {feedback && <p role="status" className="text-zinc-300">{feedback}</p>}
    </form>
  );
}
