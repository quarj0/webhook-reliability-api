"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { consumeSupportHandoff, SUPPORT_HANDOFF_DRAFT_EVENT } from "@/lib/support-handoff";
import { ArrowUpRight, CheckCircle2 } from "lucide-react";

const topics = [
  ["integration", "API & integrations"],
  ["billing", "Payments & billing"],
  ["account", "Account access"],
  ["security", "Report a security concern"],
  ["privacy", "Privacy & data requests"],
  ["other", "Other question"],
] as const;

export function SupportContactForm({
  initialTopic,
}: {
  initialTopic?: string;
}) {
  const [topic, setTopic] = useState(
    topics.some(([value]) => value === initialTopic)
      ? initialTopic!
      : "integration",
  );
  const [busy, setBusy] = useState(false);
  const [messageLength, setMessageLength] = useState(0);
  const messageInput = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    // Only client navigation can carry a draft. Keep it editable, do not
    // overwrite typed content, and never use URL/query or browser storage.
    let cancelled = false;
    const applyDraft = () => {
      if (cancelled || !messageInput.current) return;
      const draft = consumeSupportHandoff(initialTopic);
      if (draft && !messageInput.current.value) {
        messageInput.current.value = draft;
        setMessageLength(draft.length);
      }
    };
    queueMicrotask(applyDraft);
    window.addEventListener(SUPPORT_HANDOFF_DRAFT_EVENT, applyDraft);
    return () => {
      cancelled = true;
      window.removeEventListener(SUPPORT_HANDOFF_DRAFT_EVENT, applyDraft);
    };
  }, [initialTopic]);
  const [result, setResult] = useState<{ kind: "error" | "success"; message: string } | null>(null);

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;

    const form = event.currentTarget;
    const fields = new FormData(form);
    setResult(null);
    setBusy(true);
    try {
      const response = await fetch("/api/support", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.fromEntries(fields.entries())),
      });
      const data = (await response.json()) as { detail?: string };
      if (!response.ok) {
        setResult({ kind: "error", message: data.detail || "Could not send the message. Please retry later." });
        return;
      }
      form.reset();
      setMessageLength(0);
      setTopic("integration");
      setResult({ kind: "success", message: "Your message has been submitted. We'll respond using the address you provided." });
    } catch {
      setResult({ kind: "error", message: "Support is temporarily unavailable. Please retry later." });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section id="contact-form" className="space-y-6 text-zinc-100">
      <div className="space-y-2 border-b border-zinc-800/80 pb-4">
        <div className="font-mono text-[11px] uppercase tracking-wider text-orange-400">Open a ticket</div>
        <h2 className="text-xl font-semibold tracking-tight text-zinc-50">Message engineering support</h2>
        <p className="rounded-xl border border-indigo-500/25 bg-orange-500/10 px-3.5 py-2.5 text-xs leading-relaxed text-orange-200">
          Use this form for technical help, account recovery, security reports,
          billing, and privacy requests. Never include passwords, active API
          keys, OTP codes, or sensitive event payloads.
        </p>
      </div>
      {result && (
        <div role={result.kind === "error" ? "alert" : "status"} className={result.kind === "error" ? "rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-200" : "space-y-2 rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-3.5 text-xs text-emerald-100"}>
          {result.kind === "success" && <div className="flex items-center gap-2 font-medium"><CheckCircle2 className="h-4 w-4 text-emerald-400" />Support request received</div>}
          {result.message}
        </div>
      )}
      <form className="space-y-4" onSubmit={send} aria-busy={busy}>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div className="space-y-1.5">
            <label htmlFor="support-name" className="block font-mono text-xs text-zinc-300">Full name</label>
            <input id="support-name" name="name" type="text" required maxLength={120} autoComplete="name" placeholder="Your name" className="h-11 w-full rounded-xl border border-zinc-800 bg-[#09090b] px-3.5 text-sm text-zinc-100 placeholder:text-zinc-500 focus:border-orange-500 focus:outline-none" />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="support-email" className="block font-mono text-xs text-zinc-300">Email</label>
            <input id="support-email" name="email" type="email" required maxLength={254} autoComplete="email" placeholder="you@company.com" className="h-11 w-full rounded-xl border border-zinc-800 bg-[#09090b] px-3.5 text-sm text-zinc-100 placeholder:text-zinc-500 focus:border-orange-500 focus:outline-none" />
          </div>
        </div>
        <div className="space-y-1.5">
          <label htmlFor="support-topic" className="block font-mono text-xs text-zinc-300">What can we help with?</label>
          <select id="support-topic" name="topic" required value={topic} onChange={(event) => setTopic(event.target.value)} className="h-11 w-full rounded-xl border border-zinc-800 bg-[#09090b] px-3.5 text-sm text-zinc-100 focus:border-orange-500 focus:outline-none">
            {topics.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </div>
        {topic === "account" && (
          <p className="rounded-xl border border-orange-500/30 bg-orange-500/10 px-3.5 py-2.5 text-xs leading-relaxed text-orange-200">
            For lost authenticator access, include the email on your account and
            the name of a destination or app you remember. These details help
            support locate your workspace but do not replace independent
            identity verification. Never send passwords, authenticator secrets
            or recovery codes.
          </p>
        )}
        <div className="space-y-1.5">
          <label htmlFor="support-message" className="block font-mono text-xs text-zinc-300">Message</label>
          <textarea ref={messageInput} id="support-message" name="message" required minLength={15} maxLength={4000} rows={6} onChange={(event) => setMessageLength(event.target.value.length)} placeholder="Describe the issue, include a project name or event ID if helpful." className="w-full rounded-xl border border-zinc-800 bg-[#09090b] p-3.5 text-sm leading-relaxed text-zinc-100 placeholder:text-zinc-500 focus:border-orange-500 focus:outline-none" />
        </div>
        <div hidden aria-hidden="true">
          <label>Leave this empty <input type="text" name="website" tabIndex={-1} autoComplete="off" /></label>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
          <span className="font-mono text-[11px] text-zinc-500">{messageLength}/4000 chars</span>
          <button type="submit" disabled={busy} className="inline-flex h-11 items-center gap-2 rounded-xl bg-orange-500 px-5 text-sm font-medium text-white transition-colors hover:bg-orange-400 disabled:cursor-not-allowed disabled:bg-zinc-800 disabled:text-zinc-500 cursor-pointer">
            {busy ? "Sending…" : "Send message"} <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </form>
    </section>
  );
}
