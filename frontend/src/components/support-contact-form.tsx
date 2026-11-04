"use client";

import { FormEvent, useState } from "react";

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
  const [status, setStatus] = useState<{ ok: boolean; message: string } | null>(
    null,
  );

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setStatus(null);
    const form = event.currentTarget;
    const fields = new FormData(form);
    setBusy(true);
    try {
      const response = await fetch("/api/support", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.fromEntries(fields.entries())),
      });
      const data = (await response.json()) as { detail?: string };
      if (!response.ok) {
        setStatus({
          ok: false,
          message:
            data.detail || "Could not send the message. Please retry later.",
        });
        return;
      }
      form.reset();
      setTopic("integration");
      setStatus({
        ok: true,
        message:
          "Your message has been submitted. We'll respond using the address you provided.",
      });
    } catch {
      setStatus({
        ok: false,
        message: "Support is temporarily unavailable. Please retry later.",
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section id="contact-form" className="contact-panel">
      <h2>Send us a message</h2>
      <p>
        Use this form for technical help, account recovery, security reports,
        billing and privacy requests. Do not include passwords, active API keys
        or sensitive event payloads.
      </p>
      {status && (
        <div
          role={status.ok ? "status" : "alert"}
          className={status.ok ? "contact-success" : "contact-error"}
        >
          {status.message}
        </div>
      )}
      <form className="contact-form" onSubmit={send}>
        <div className="contact-grid">
          <label>
            Full name
            <input
              name="name"
              type="text"
              required
              maxLength={120}
              autoComplete="name"
              placeholder="Your name"
            />
          </label>
          <label>
            Email
            <input
              name="email"
              type="email"
              required
              maxLength={254}
              autoComplete="email"
              placeholder="you@company.com"
            />
          </label>
        </div>
        <label>
          What can we help with?
          <select
            name="topic"
            required
            value={topic}
            onChange={(event) => setTopic(event.target.value)}
          >
            {topics.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        {topic === "account" && (
          <p className="contact-recovery-guidance">
            For lost authenticator access, include the email on your account and
            the name of a destination or app you remember. These details help
            support locate your workspace but do not replace independent
            identity verification. Never send passwords, authenticator secrets
            or recovery codes.
          </p>
        )}
        <label>
          Message
          <textarea
            name="message"
            required
            minLength={15}
            maxLength={4000}
            rows={7}
            placeholder="Describe the issue, include a project name or event ID if helpful."
          />
        </label>
        <div className="contact-honeypot" aria-hidden="true">
          <label>
            Leave this empty{" "}
            <input
              type="text"
              name="website"
              tabIndex={-1}
              autoComplete="off"
            />
          </label>
        </div>
        <button className="button button-dark" type="submit" disabled={busy}>
          {busy ? "Sending..." : "Send message"}{" "}
          <span aria-hidden="true">↗</span>
        </button>
      </form>
    </section>
  );
}
