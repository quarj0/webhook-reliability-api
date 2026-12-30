"use client";

import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { accountSecurityRequest } from "./account-security-request";

const input = "min-w-0 grow rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-zinc-100";
const button = "rounded-lg bg-indigo-600 px-3 py-2 font-medium text-white disabled:opacity-50";
const path = "/api/account/email-change";
type Pending = { email: string; expiresAt: number; challenge: string };

function pendingReceipt(value: unknown): Pending {
  if (!value || typeof value !== "object") throw new Error("Could not verify the pending email change.");
  const receipt = value as Record<string, unknown>;
  const expiresAt = typeof receipt.expires_at === "string" ? Date.parse(receipt.expires_at) : NaN;
  if (typeof receipt.pending_email !== "string" || !receipt.pending_email ||
      typeof receipt.challenge !== "string" || !/^[a-f0-9]{64}$/.test(receipt.challenge) ||
      !Number.isFinite(expiresAt)) throw new Error("Could not verify the pending email change.");
  return { email: receipt.pending_email, expiresAt, challenge: receipt.challenge };
}

async function currentPending(signal?: AbortSignal) {
  const result = await accountSecurityRequest<{ pending?: unknown }>(path, undefined, signal);
  return result.pending === null ? null : pendingReceipt(result.pending);
}

export function LiveEmailChange({ enabled, currentEmail, onChanged }: {
  enabled: boolean;
  currentEmail: string;
  onChanged: () => void;
}) {
  const id = useId();
  const pendingAction = useRef(false);
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const [ready, setReady] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [loadRevision, setLoadRevision] = useState(0);

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    void currentPending(controller.signal).then(value => {
      if (controller.signal.aborted) return;
      setPending(value);
      setCode("");
      setReady(true);
    }).catch(error => {
      if (controller.signal.aborted) return;
      setReady(false);
      setFeedback(error instanceof Error ? error.message : "Could not load email change.");
    });
    return () => controller.abort();
  }, [enabled, currentEmail, loadRevision]);

  async function cancel() {
    if (!enabled || !ready || !pending || pendingAction.current) return;
    pendingAction.current = true;
    setBusy(true);
    setFeedback("");
    try {
      const response = await fetch(path, {
        method: "DELETE", credentials: "same-origin", cache: "no-store",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ challenge: pending.challenge }),
      });
      if (response.status !== 204) throw new Error("Could not cancel email change. Try again.");
      setCode("");
      const remaining = await currentPending();
      setPending(remaining);
      setFeedback(remaining ? "A newer email change is pending." : "Email change canceled.");
    } catch (error) {
      setFeedback(error instanceof Error ? error.message : "Could not cancel email change.");
    } finally {
      pendingAction.current = false;
      setBusy(false);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!enabled || !ready || pendingAction.current) return;
    if (pending && pending.expiresAt <= Date.now()) {
      setFeedback("This verification code expired. Cancel or reload to request a new code.");
      return;
    }
    pendingAction.current = true;
    setBusy(true);
    setFeedback("");
    try {
      if (pending) {
        const result = await accountSecurityRequest<{ email?: string }>(path + "/confirm", { code, challenge: pending.challenge });
        if (result.email?.toLowerCase() !== pending.email.toLowerCase()) throw new Error("Could not confirm the new email. Reload to check your account.");
        setPending(null);
        setCode("");
        setEmail("");
        setFeedback("Your primary email changed. Other browser sessions were signed out.");
        onChanged();
      } else {
        const target = email.trim().toLowerCase();
        if (target === currentEmail.toLowerCase()) throw new Error("Enter a different email address.");
        const result = pendingReceipt(await accountSecurityRequest<unknown>(path, { email: target }));
        if (result.email.toLowerCase() !== target || result.expiresAt <= Date.now()) throw new Error("Could not confirm that a verification code was sent.");
        setPending(result);
      }
    } catch (error) {
      setFeedback(error instanceof Error ? error.message : "Could not update your email.");
    } finally {
      pendingAction.current = false;
      setBusy(false);
    }
  }

  const disabled = busy || !enabled || !ready;
  return (
    <form onSubmit={submit} className="space-y-2.5">
      {!enabled && <p className="text-zinc-400">Email changes require your authenticated account service.</p>}
      {enabled && !ready && <button type="button" className="text-zinc-400 underline" onClick={() => setLoadRevision(value => value + 1)}>Refresh email change status</button>}
      {pending ? (
        <>
          <p className="text-zinc-300">Enter the six-digit code sent to <strong className="break-all">{pending.email}</strong>.</p>
          <label className="block text-zinc-400" htmlFor={id}>Verification code</label>
          <div className="flex flex-wrap gap-2">
            <input className={input} id={id} autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}"
              maxLength={6} required disabled={disabled} value={code} onChange={e => setCode(e.target.value.replace(/\D/g, ""))} />
            <button type="submit" className={button} disabled={disabled}>Verify &amp; Switch</button>
            <button type="button" className="text-zinc-400 underline" disabled={disabled} onClick={() => void cancel()}>Use a different address</button>
          </div>
        </>
      ) : (
        <>
          <label className="block text-zinc-400" htmlFor={id}>New Email Address</label>
          <div className="flex flex-wrap gap-2">
            <input className={input} id={id} type="email" autoComplete="email" maxLength={150} required
              disabled={disabled} value={email} placeholder="new-address@yourdomain.com" onChange={e => setEmail(e.target.value)} />
            <button type="submit" className={button} disabled={disabled}>Send Verification</button>
          </div>
          {enabled && <p className="text-zinc-400">Changing your account email requires a recent sign-in.</p>}
        </>
      )}
      {feedback && <p role="status" className="text-zinc-300">{feedback}</p>}
    </form>
  );
}
