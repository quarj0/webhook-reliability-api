"use client";

import "@/app/support/hs-support.css";
import { FormEvent, useEffect, useRef, useState } from "react";

type Ticket = {
  id: string;
  reference: string;
  subject: string;
  status: string;
  updated_at: string;
  email_required: boolean;
  assigned: boolean;
  unread: boolean;
  satisfaction: number | null;
};
type Message = { id: string; role: string; content: string; created_at: string };
type Thread = Ticket & {
  presence_version?: number;
  description: string;
  transcript: Message[];
  messages: Message[];
  next_page: number | null;
  last_staff_message_id: string | null;
};

const active = (status: string) => ["open", "in_progress"].includes(status);
const label = (status: string) => status.replaceAll("_", " ");
const presenceIntervalMs = 15000;
const allowsPresence = (thread: Thread) =>
  thread.presence_version === 1 && active(thread.status) && !thread.email_required;

async function load<T>(
  query: string,
  signal?: AbortSignal,
  body?: object,
): Promise<T> {
  const response = await fetch("/api/support/human?" + query, {
    cache: "no-store",
    signal,
    ...(body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : {}),
  });
  if (response.status === 401 || response.status === 403)
    throw new Error("Sign in to access your support conversations.");
  const data = await response.json();
  if (!response.ok)
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : "Could not load support. Try again.",
    );
  return data as T;
}

export function HumanSupportThread({
  initialTicket,
  initialDraft = "",
  onBack,
}: {
  initialTicket: string;
  initialDraft?: string;
  onBack: () => void;
}) {
  const [selected, setSelected] = useState(initialTicket);
  const [tickets, setTickets] = useState<Ticket[]>([]);
  const [loadedTicketPage, setLoadedTicketPage] = useState<number | null>(null);
  const [thread, setThread] = useState<Thread | null>(null);
  const [page, setPage] = useState(1);
  const [next, setNext] = useState<number | null>(null);
  const [older, setOlder] = useState<Message[]>([]);
  const [olderPage, setOlderPage] = useState<number | null | undefined>(undefined);
  const [draft, setDraft] = useState(initialDraft);
  const [recoveredDraft, setRecoveredDraft] = useState(Boolean(initialDraft));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const sending = useRef(false);
  const generation = useRef(0);
  const latestRead = useRef<AbortController | null>(null);
  const readMessage = useRef<string | null>(null);
  const latestPageKey = useRef<string | null>(null);
  const lastPresence = useRef<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let controller: AbortController | undefined;
    const version = ++generation.current;
    const run = async () => {
      if (cancelled || document.hidden || sending.current) {
        if (!cancelled) timer = setTimeout(run, 15000);
        return;
      }
      controller?.abort();
      controller = new AbortController();
      latestRead.current = controller;
      try {
        if (selected) {
          const data = await load<Thread>(
            "ticket=" + encodeURIComponent(selected),
            controller.signal,
          );
          if (!cancelled && version === generation.current) {
            setThread(data);
            const now = Date.now();
            if (
              data.id === selected &&
              allowsPresence(data) &&
              !document.hidden &&
              document.hasFocus() &&
              (lastPresence.current === null ||
                now - lastPresence.current >= presenceIntervalMs)
            ) {
              lastPresence.current = now;
              void load(
                "ticket=" + encodeURIComponent(selected),
                controller.signal,
                { action: "presence" },
              ).catch(() => {});
            }
            const pageKey = JSON.stringify(data.messages.map((m) => m.id));
            const shifted = latestPageKey.current !== pageKey;
            latestPageKey.current = pageKey;
            setOlder((items) => [
              ...new Map(
                [...items, ...data.messages].map((m) => [m.id, m]),
              ).values(),
            ]);
            setOlderPage((current) =>
              shifted || current === undefined ? data.next_page : current,
            );
            if (
              !document.hidden &&
              data.unread &&
              data.last_staff_message_id &&
              readMessage.current !== data.last_staff_message_id
            ) {
              const id = data.last_staff_message_id;
              readMessage.current = id;
              try {
                await load(
                  "ticket=" + encodeURIComponent(selected),
                  controller.signal,
                  { action: "read", message_id: id },
                );
              } catch {
                if (readMessage.current === id) readMessage.current = null;
              }
            }
          }
        } else {
          const data = await load<{ tickets: Ticket[]; next_page: number | null }>(
            "page=" + page,
            controller.signal,
          );
          if (!cancelled && version === generation.current) {
            setTickets(data.tickets);
            setNext(data.next_page);
            setLoadedTicketPage(page);
          }
        }
        if (!cancelled) setError("");
      } catch (e) {
        if (!cancelled && !controller.signal.aborted) {
          setError(e instanceof Error ? e.message : "Support unavailable.");
          latestPageKey.current = null;
          setThread(null);
          setTickets([]);
          setLoadedTicketPage(null);
          setOlder([]);
          setOlderPage(undefined);
        }
      } finally {
        if (!cancelled) timer = setTimeout(run, 15000);
      }
    };
    void run();
    return () => {
      cancelled = true;
      controller?.abort();
      clearTimeout(timer);
    };
  }, [selected, page, refresh]);

  function select(id: string) {
    generation.current++;
    readMessage.current = null;
    latestPageKey.current = null;
    setSelected(id);
    setThread(null);
    setOlder([]);
    setOlderPage(undefined);
    setDraft("");
    setRecoveredDraft(false);
    setError("");
  }

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!thread || sending.current || !draft.trim()) return;
    const version = generation.current;
    sending.current = true;
    latestRead.current?.abort();
    setBusy(true);
    setError("");
    try {
      await load<Ticket>("ticket=" + encodeURIComponent(thread.id), undefined, {
        message: draft.trim(),
        version: thread.updated_at,
      });
      if (version === generation.current) {
        setDraft("");
        setRecoveredDraft(false);
        setRefresh((x) => x + 1);
      }
    } catch (e) {
      if (version === generation.current) {
        setError(
          (e instanceof Error ? e.message : "Could not send message.") +
            " Refresh before trying again.",
        );
      }
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  async function ticketAction(action: "reopen" | "rate", rating?: number) {
    if (!thread || sending.current || busy) return;
    if (action === "reopen" && !window.confirm("Reopen this support ticket?"))
      return;
    const version = generation.current;
    sending.current = true;
    latestRead.current?.abort();
    setBusy(true);
    setError("");
    try {
      await load("ticket=" + encodeURIComponent(thread.id), undefined, {
        action,
        version: thread.updated_at,
        ...(rating === undefined ? {} : { rating }),
      });
      if (version === generation.current) setRefresh((x) => x + 1);
    } catch (e) {
      if (version === generation.current) {
        setError(
          e instanceof Error ? e.message : "Could not update ticket.",
        );
      }
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  async function loadOlder() {
    if (!thread || !olderPage || busy) return;
    const version = generation.current;
    setBusy(true);
    try {
      const data = await load<Thread>(
        "ticket=" + encodeURIComponent(thread.id) + "&page=" + olderPage,
      );
      if (version === generation.current) {
        setOlder((items) => [...data.messages, ...items]);
        setOlderPage(data.next_page);
      }
    } catch (e) {
      if (version === generation.current) {
        setError(e instanceof Error ? e.message : "Could not load messages.");
      }
    } finally {
      setBusy(false);
    }
  }

  const displayed = thread
    ? [
        ...new Map(
          [...older, ...thread.messages].map((m) => [m.id, m]),
        ).values(),
      ].sort(
        (a, b) =>
          a.created_at.localeCompare(b.created_at) || a.id.localeCompare(b.id),
      )
    : [];

  return (
    <div className="hs-support-ticket-view space-y-4">
      <div
        className="hs-support-toolbar"
        role="group"
        aria-label="Support ticket navigation"
      >
        <button
          type="button"
          className="hs-support-btn"
          disabled={busy}
          onClick={onBack}
        >
          ← Back to AI support
        </button>
        {selected && (
          <button
            type="button"
            className="hs-support-btn"
            disabled={busy}
            onClick={() => select("")}
          >
            All tickets
          </button>
        )}
        <button
          type="button"
          className="hs-support-btn"
          disabled={busy}
          onClick={() => setRefresh((x) => x + 1)}
        >
          Refresh
        </button>
      </div>

      {error && (
        <p className="hs-support-error" role="alert">
          {error}
        </p>
      )}

      {!selected ? (
        <section
          className="hs-support-card"
          aria-labelledby="hs-support-tickets-title"
        >
          <h3 id="hs-support-tickets-title" className="text-lg font-semibold">
            Your support tickets
          </h3>
          {!error && loadedTicketPage !== page && (
            <p className="mt-2 text-sm text-zinc-400" role="status">
              Loading your tickets…
            </p>
          )}
          {!error && loadedTicketPage === page && !tickets.length && (
            <p className="mt-2 text-sm text-zinc-400">
              No tickets yet. You can request human support from the conversation.
            </p>
          )}
          {loadedTicketPage === page && tickets.length > 0 && (
            <ul className="hs-support-list">
              {tickets.map((t) => (
                <li key={t.id}>
                  <button type="button" onClick={() => select(t.id)}>
                    <strong>{t.subject}</strong>
                    <span className="text-xs text-zinc-400">
                      {t.reference} · {label(t.status)}
                      {t.unread ? " · New reply" : ""}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {(page > 1 || next) && (
            <div
              className="hs-support-toolbar mt-4"
              role="group"
              aria-label="Ticket pages"
            >
              <button
                type="button"
                className="hs-support-btn"
                disabled={page === 1 || loadedTicketPage !== page}
                onClick={() => setPage((p) => p - 1)}
              >
                Previous
              </button>
              <button
                type="button"
                className="hs-support-btn"
                disabled={!next || loadedTicketPage !== page}
                onClick={() => setPage(next ?? 1)}
              >
                Next
              </button>
            </div>
          )}
        </section>
      ) : thread ? (
        <section className="hs-support-card space-y-4">
          <div className="hs-support-handoff-banner">
            <div>
              <strong>AI → Human escalation</strong> ·{" "}
              {active(thread.status)
                ? thread.assigned
                  ? "Assigned to a Hookstride engineer."
                  : "Queued for human triage with your AI transcript attached."
                : "Conversation closed or resolved."}
            </div>
            <span className="hs-support-badge">
              {thread.reference} · {label(thread.status)}
            </span>
          </div>

          <div>
            <h3 className="text-xl font-semibold">{thread.subject}</h3>
            <p className="mt-1 text-sm text-zinc-300">{thread.description}</p>
            {allowsPresence(thread) && (
              <p className="mt-1 text-xs text-orange-300">
                Support can see when you’re active in this ticket.
              </p>
            )}
          </div>

          {thread.transcript.length > 0 && (
            <details className="hs-support-transcript">
              <summary className="cursor-pointer text-sm font-medium text-orange-300">
                AI handoff transcript ({thread.transcript.length} messages)
              </summary>
              <div className="mt-3 space-y-2">
                {thread.transcript.map((m) => (
                  <div key={m.id} className="hs-support-message">
                    <strong className="text-xs text-zinc-400">
                      {m.role === "user" ? "You" : "AI support"}
                    </strong>
                    <p
                      className="mt-1 text-sm"
                      style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}
                    >
                      {m.content}
                    </p>
                  </div>
                ))}
              </div>
            </details>
          )}

          <div
            className="hs-support-messages"
            role="log"
            aria-live="polite"
            aria-label="Human support conversation"
          >
            {olderPage && (
              <button
                type="button"
                className="hs-support-btn"
                disabled={busy}
                onClick={() => void loadOlder()}
              >
                Load earlier messages
              </button>
            )}
            {displayed.map((m) => (
              <div
                key={m.id}
                className={
                  "hs-support-message " +
                  (m.role === "customer"
                    ? "hs-support-user"
                    : "hs-support-assistant")
                }
              >
                <strong className="text-xs text-zinc-300">
                  {m.role === "customer" ? "You" : "Hookstride support agent"}
                </strong>
                <p
                  className="mt-1 text-sm"
                  style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}
                >
                  {m.content}
                </p>
                <small className="text-xs text-zinc-500">
                  {new Date(m.created_at).toLocaleString()}
                </small>
              </div>
            ))}
          </div>

          {!active(thread.status) && (
            <div className="space-y-3 border-t border-zinc-800 pt-4">
              {thread.status === "resolved" && !thread.email_required && (
                <button
                  type="button"
                  className="hs-support-btn"
                  disabled={busy}
                  onClick={() => void ticketAction("reopen")}
                >
                  Reopen ticket
                </button>
              )}
              {thread.satisfaction != null ? (
                <p className="text-sm text-emerald-300">
                  Thank you for rating support: {thread.satisfaction}/5.
                </p>
              ) : (
                ["resolved", "closed"].includes(thread.status) && (
                  <section aria-label="Rate your support experience">
                    <h4 className="text-sm font-semibold">
                      Rate your support experience
                    </h4>
                    <p className="text-xs text-zinc-400">
                      Choose 1 (not helpful) to 5 (very helpful).
                    </p>
                    <div className="hs-support-rating-row">
                      {[1, 2, 3, 4, 5].map((rating) => (
                        <button
                          key={rating}
                          type="button"
                          className="hs-support-btn"
                          disabled={busy}
                          aria-label={"Rate " + rating + " out of 5"}
                          onClick={() => void ticketAction("rate", rating)}
                        >
                          {rating}
                        </button>
                      ))}
                    </div>
                  </section>
                )
              )}
            </div>
          )}

          {thread.email_required ? (
            <p className="text-sm text-zinc-300">
              Continue by email at{" "}
              <a
                className="underline text-orange-300"
                href={
                  "mailto:support@hookstride.com?subject=" +
                  encodeURIComponent(thread.reference)
                }
              >
                support@hookstride.com
              </a>
              . Include reference <strong>{thread.reference}</strong>. Do not send
              credentials or verification codes.
            </p>
          ) : (
            active(thread.status) && (
              <form
                className="space-y-3 border-t border-zinc-800 pt-4"
                onSubmit={send}
                aria-busy={busy}
              >
                {recoveredDraft && (
                  <p className="text-xs text-orange-300" role="status">
                    This conversation is already open. Your message is below and
                    hasn’t been sent yet.
                  </p>
                )}
                <label className="block text-sm">
                  Message to your support agent
                  <textarea
                    className="hs-support-textarea"
                    rows={3}
                    maxLength={4000}
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    disabled={busy}
                  />
                </label>
                <button
                  className="hs-support-primary"
                  disabled={busy || !draft.trim()}
                >
                  {busy ? "Sending…" : "Send message"}
                </button>
              </form>
            )
          )}
        </section>
      ) : (
        !error && <p role="status">Loading support conversation…</p>
      )}
    </div>
  );
}