"use client";

import { FormEvent, useState } from "react";
import Link from "next/link";
import { ArrowUpRight, CheckCircle2 } from "lucide-react";

type TopicValue = "api" | "account" | "billing" | "security" | "privacy" | "other";

const TOPIC_OPTIONS: Array<{ value: TopicValue; label: string }> = [
  { value: "api", label: "API & integrations" },
  { value: "account", label: "Accounts & SAML SSO" },
  { value: "billing", label: "Billing & Flex credits" },
  { value: "security", label: "Security & disclosures" },
  { value: "privacy", label: "Privacy & DPA" },
  { value: "other", label: "General enquiry" },
];

function normalizeTopic(topic?: string): TopicValue {
  if (
    topic === "api" ||
    topic === "account" ||
    topic === "billing" ||
    topic === "security" ||
    topic === "privacy" ||
    topic === "other"
  ) {
    return topic;
  }
  return "api";
}

type CreatedTicket = {
  id?: string;
  ticket_id?: string;
  reference?: string;
  guest_ticket_url?: string;
};

export function SupportContactForm({
  initialTopic,
}: {
  initialTopic?: string;
}) {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [topic, setTopic] = useState<TopicValue>(() => normalizeTopic(initialTopic));
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [created, setCreated] = useState<CreatedTicket | null>(null);

  const canSubmit =
    !busy &&
    name.trim().length > 0 &&
    email.trim().length > 0 &&
    message.trim().length > 0;

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canSubmit) return;

    setBusy(true);
    setError("");
    setCreated(null);

    try {
      const response = await fetch("/api/support/tickets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: name.trim(),
          email: email.trim(),
          topic,
          subject: `${TOPIC_OPTIONS.find((t) => t.value === topic)?.label ?? "Support"} — ${name.trim()}`,
          description: message.trim(),
          source: "support_page_form",
        }),
      });

      const data = (await response.json().catch(() => ({}))) as CreatedTicket & {
        detail?: string;
      };

      if (!response.ok) {
        throw new Error(data.detail || "Could not submit your support request.");
      }

      setCreated(data);
      setMessage("");
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Could not submit your support request.",
      );
    } finally {
      setBusy(false);
    }
  }

  const ticketRef = created?.reference || created?.id || created?.ticket_id;

  return (
    <div className="space-y-6 text-zinc-100">
      <div className="space-y-2 border-b border-zinc-800/80 pb-4">
        <div className="font-mono text-[11px] uppercase tracking-wider text-orange-400">
          Open a ticket
        </div>
        <h2 className="text-xl font-semibold tracking-tight text-zinc-50">
          Message engineering support
        </h2>
        <p className="rounded-xl border border-indigo-500/25 bg-orange-500/10 px-3.5 py-2.5 text-xs leading-relaxed text-orange-200">
          Use this form for technical help, account recovery, security reports,
          billing, and privacy requests. Never include passwords, active API
          keys, OTP codes, or sensitive event payloads.
        </p>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-200"
        >
          {error}
        </div>
      )}

      {created && (
        <div
          role="status"
          className="space-y-2 rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-3.5 text-xs text-emerald-100"
        >
          <div className="flex items-center gap-2 font-medium">
            <CheckCircle2 className="h-4 w-4 text-emerald-400" />
            Support request received
            {ticketRef ? ` · ${ticketRef}` : ""}
          </div>
          <p className="text-emerald-200/90">
            Track async replies in your workspace or via email verification.
          </p>
          {created.guest_ticket_url && (
            <Link
              href={created.guest_ticket_url}
              className="inline-flex items-center gap-1 font-mono text-emerald-300 underline underline-offset-4"
            >
              Open guest conversation <ArrowUpRight className="h-3.5 w-3.5" />
            </Link>
          )}
        </div>
      )}

      <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div className="space-y-1.5">
            <label
              htmlFor="support-name"
              className="block font-mono text-xs text-zinc-300"
            >
              Full name
            </label>
            <input
              id="support-name"
              name="name"
              type="text"
              required
              autoComplete="name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Your name"
              className="h-11 w-full rounded-xl border border-zinc-800 bg-[#09090b] px-3.5 text-sm text-zinc-100 placeholder:text-zinc-500 focus:border-orange-500 focus:outline-none"
            />
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="support-email"
              className="block font-mono text-xs text-zinc-300"
            >
              Email
            </label>
            <input
              id="support-email"
              name="email"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@company.com"
              className="h-11 w-full rounded-xl border border-zinc-800 bg-[#09090b] px-3.5 text-sm text-zinc-100 placeholder:text-zinc-500 focus:border-orange-500 focus:outline-none"
            />
          </div>
        </div>

        <div className="space-y-1.5">
          <label
            htmlFor="support-topic"
            className="block font-mono text-xs text-zinc-300"
          >
            What can we help with?
          </label>
          <select
            id="support-topic"
            name="topic"
            value={topic}
            onChange={(e) => setTopic(normalizeTopic(e.target.value))}
            className="h-11 w-full rounded-xl border border-zinc-800 bg-[#09090b] px-3.5 text-sm text-zinc-100 focus:border-orange-500 focus:outline-none"
          >
            {TOPIC_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        <div className="space-y-1.5">
          <label
            htmlFor="support-message"
            className="block font-mono text-xs text-zinc-300"
          >
            Message
          </label>
          <textarea
            id="support-message"
            name="message"
            required
            rows={6}
            maxLength={4000}
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            placeholder="Describe the issue, include a project name or event ID if helpful."
            className="w-full rounded-xl border border-zinc-800 bg-[#09090b] p-3.5 text-sm leading-relaxed text-zinc-100 placeholder:text-zinc-500 focus:border-orange-500 focus:outline-none"
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
          <span className="font-mono text-[11px] text-zinc-500">
            {message.length}/4000 chars
          </span>
          <button
            type="submit"
            disabled={!canSubmit}
            className="inline-flex h-11 items-center gap-2 rounded-xl bg-orange-500 px-5 text-sm font-medium text-white transition-colors hover:bg-orange-400 disabled:cursor-not-allowed disabled:bg-zinc-800 disabled:text-zinc-500 cursor-pointer"
          >
            {busy ? "Sending…" : "Send message"}
            <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </form>
    </div>
  );
}