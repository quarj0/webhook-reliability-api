"use client";

import "@/app/support/hs-support.css";
import { useCallback, useEffect, useState, type FormEvent } from "react";

type Message = {
  id: string;
  role: "customer" | "human";
  content: string;
  created_at: string;
};
type Thread = {
  reference: string;
  subject: string;
  status: string;
  updated_at: string;
  description: string;
  can_reply: boolean;
  assigned: boolean;
  next_page: number | null;
  messages: Message[];
};

const statusNames: Record<string, string> = {
  open: "Waiting for a support agent",
  pending: "Waiting for a reply",
  resolved: "Resolved",
  closed: "Closed",
};

const readable = "whitespace-pre-wrap [overflow-wrap:anywhere]";

export function GuestSupportTicket({ ticket }: { ticket: string }) {
  const endpoint = "/api/support/guest/" + ticket;
  const [stage, setStage] = useState<"loading" | "email" | "code" | "thread">("loading");
  const [thread, setThread] = useState<Thread | null>(null);
  const [older, setOlder] = useState<Message[]>([]);
  const [nextPage, setNextPage] = useState<number | null>(null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      const response = await fetch(endpoint, { cache: "no-store", signal });
      if (response.status === 401) {
        setThread(null);
        setOlder([]);
        setNextPage(null);
        setDraft("");
        setStage("email");
        return;
      }
      if (!response.ok) throw new Error();
      const data = (await response.json()) as Thread;
      setThread(data);
      setOlder([]);
      setNextPage(data.next_page);
      setStage("thread");
    } catch {
      if (!signal?.aborted) {
        setError("Could not open the conversation. Try refreshing.");
      }
    }
  }, [endpoint]);

  useEffect(() => {
    const controller = new AbortController();
    void Promise.resolve().then(() => load(controller.signal));
    return () => controller.abort();
  }, [load]);

  async function send(
    event: FormEvent<HTMLFormElement>,
    action: "start" | "verify" | "reply" | "forget",
  ) {
    event.preventDefault();
    if (busy) return;
    const fields = new FormData(event.currentTarget);
    const body =
      action === "start"
        ? { email: String(fields.get("email") ?? "").trim() }
        : action === "verify"
          ? { code: fields.get("code") }
          : action === "reply"
            ? { message: draft, version: thread?.updated_at }
            : {};
    setError("");
    setBusy(true);
    try {
      const response = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, ...body }),
      });
      if (response.status === 401) {
        await load();
        setError("Your access expired. Verify your email again.");
        return;
      }
      if (!response.ok) {
        const data = (await response.json()) as { detail?: string };
        throw new Error(data.detail ?? "Could not complete the request.");
      }
      if (action === "start") setStage("code");
      else {
        if (action === "reply") setDraft("");
        await load();
      }
    } catch (failure) {
      setError(
        failure instanceof Error
          ? failure.message
          : "Could not complete the request.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function loadOlder() {
    if (busy || nextPage === null) return;
    setBusy(true);
    setError("");
    try {
      const response = await fetch(endpoint + "?page=" + nextPage, {
        cache: "no-store",
      });
      if (response.status === 401) {
        await load();
        return;
      }
      if (!response.ok) throw new Error();
      const data = (await response.json()) as Thread;
      setOlder((previous) => [...data.messages, ...previous]);
      setNextPage(data.next_page);
    } catch {
      setError("Could not load older messages. Try again.");
    } finally {
      setBusy(false);
    }
  }

  const messages = Array.from(
    new Map(
      [...older, ...(thread?.messages ?? [])].map((message) => [
        message.id,
        message,
      ]),
    ).values(),
  );

  return (
    <section className="space-y-4" aria-label="Guest support conversation">
      {error && (
        <p className="hs-support-error" role="alert">
          {error}
        </p>
      )}
      {stage === "loading" &&
        (error ? (
          <button
            className="hs-support-btn"
            type="button"
            onClick={() => {
              setError("");
              void load();
            }}
          >
            Refresh conversation
          </button>
        ) : (
          <p role="status">Opening your conversation…</p>
        ))}

      {stage === "email" && (
        <form
          className="hs-support-card space-y-3"
          onSubmit={(event) => void send(event, "start")}
        >
          <span className="hs-support-badge">Step 1 · Ownership check</span>
          <h2 className="text-xl font-semibold">Verify your email</h2>
          <p className="text-sm text-zinc-400">
            Use the same address you entered when opening this support ticket.
          </p>
          <label className="block text-sm">
            Email address
            <input
              className="hs-support-input"
              name="email"
              type="email"
              autoComplete="email"
              maxLength={254}
              required
            />
          </label>
          <button className="hs-support-primary" disabled={busy} type="submit">
            Send verification code
          </button>
        </form>
      )}

      {stage === "code" && (
        <form
          className="hs-support-card space-y-3"
          onSubmit={(event) => void send(event, "verify")}
        >
          <span className="hs-support-badge">Step 2 · 8-digit code</span>
          <h2 className="text-xl font-semibold">Enter your verification code</h2>
          <p className="text-sm text-zinc-400">
            If the email matches the request, you’ll receive an eight-digit code.
          </p>
          <label className="block text-sm">
            Verification code
            <input
              className="hs-support-input font-mono tracking-widest"
              name="code"
              inputMode="numeric"
              autoComplete="one-time-code"
              pattern="[0-9]{8}"
              maxLength={8}
              required
            />
          </label>
          <div className="flex flex-wrap gap-2.5">
            <button className="hs-support-primary" disabled={busy} type="submit">
              Open conversation
            </button>
            <button
              className="hs-support-btn"
              disabled={busy}
              type="button"
              onClick={() => {
                setError("");
                setStage("email");
              }}
            >
              Use a different email or resend
            </button>
          </div>
        </form>
      )}

      {stage === "thread" && thread && (
        <div className="space-y-4">
          <header className="hs-support-card space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="hs-support-badge">{thread.reference}</span>
              <span className="hs-support-badge">
                {statusNames[thread.status] ??
                  (thread.assigned
                    ? "Assigned to a support agent"
                    : "Waiting for a support agent")}
              </span>
            </div>
            <h2 className={readable + " text-xl font-semibold"}>
              {thread.subject}
            </h2>
            <p className="text-xs text-zinc-400">
              Async support queue — replies appear here when an engineer responds.
            </p>
            <div className="flex flex-wrap gap-2.5 pt-1">
              <button
                className="hs-support-btn"
                type="button"
                disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  setError("");
                  await load();
                  setBusy(false);
                }}
              >
                Refresh conversation
              </button>
              <form onSubmit={(event) => void send(event, "forget")}>
                <button
                  type="submit"
                  className="hs-support-btn"
                  disabled={busy}
                >
                  Lock conversation on this browser
                </button>
              </form>
            </div>
          </header>

          <article className="hs-support-card">
            <p className="text-xs font-medium text-orange-300">Initial request · You</p>
            <p className={readable + " mt-1 text-sm"}>{thread.description}</p>
          </article>

          {nextPage !== null && (
            <button
              className="hs-support-btn"
              disabled={busy}
              type="button"
              onClick={() => void loadOlder()}
            >
              Load older replies
            </button>
          )}

          <ol className="hs-support-messages" aria-label="Support replies">
            {messages.map((message) => (
              <li
                key={message.id}
                className={
                  "hs-support-message " +
                  (message.role === "human" ? "" : "hs-support-user")
                }
              >
                <p className="text-xs font-medium text-zinc-300">
                  {message.role === "human" ? "Hookstride support agent" : "You"}
                </p>
                <p className={readable + " mt-1 text-sm"}>{message.content}</p>
              </li>
            ))}
          </ol>

          {thread.can_reply && (
            <form
              className="hs-support-card space-y-3"
              onSubmit={(event) => void send(event, "reply")}
            >
              <label className="block text-sm">
                Reply to support
                <textarea
                  className="hs-support-textarea"
                  value={draft}
                  onChange={(event) => setDraft(event.target.value)}
                  required
                  maxLength={4000}
                  rows={4}
                />
              </label>
              <button
                type="submit"
                className="hs-support-primary"
                disabled={busy || !draft.trim()}
              >
                Send reply
              </button>
            </form>
          )}
        </div>
      )}
    </section>
  );
}