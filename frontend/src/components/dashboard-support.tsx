"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { ExternalLink, Sparkles } from "lucide-react";
import { safeSupportHref, SupportMarkdown } from "@/components/support-markdown";

const panel = "space-y-4 rounded-xl border border-zinc-200 bg-white p-5 text-zinc-900 [html[data-theme=dark]_&]:border-zinc-800/90 [html[data-theme=dark]_&]:bg-[#111113] [html[data-theme=dark]_&]:text-zinc-100";
const field = "min-w-0 rounded-lg border border-zinc-300 bg-zinc-50 px-3 py-2 text-sm [html[data-theme=dark]_&]:border-zinc-800 [html[data-theme=dark]_&]:bg-[#09090b]";
const primary = "rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50";
const secondary = "w-full rounded-lg border border-zinc-300 bg-zinc-50 py-2 text-xs font-medium hover:bg-zinc-100 disabled:opacity-50 [html[data-theme=dark]_&]:border-zinc-700 [html[data-theme=dark]_&]:bg-zinc-900 [html[data-theme=dark]_&]:hover:bg-zinc-800";

const isUnsupported = (status: number) => [404, 405, 501].includes(status);

type Reference = { title: string; url: string };
async function supportProblem(response: Response, fallback: string) {
  const data = await response.json().catch(() => null);
  return typeof data?.detail === "string" ? data.detail : fallback;
}

async function* supportFrames(body: ReadableStream<Uint8Array>) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop() ?? "";
      if (done && buffer.trim()) frames.push(buffer);
      for (const frame of frames) {
        const lines = frame.split(/\r?\n/);
        const name = lines.find(line => line.startsWith("event:"))?.slice(6).trim();
        const payload = lines.filter(line => line.startsWith("data:")).map(line => line.slice(5).trimStart()).join("\n");
        if (!name || !payload) continue;
        let data: unknown;
        try { data = JSON.parse(payload); } catch { continue; }
        if (data && typeof data === "object" && !Array.isArray(data)) yield { name, data: data as Record<string, unknown> };
      }
      if (done) return;
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

export function DashboardSupport() {
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState("");
  const [references, setReferences] = useState<Reference[]>([]);
  const [aiUnavailable, setAiUnavailable] = useState(false);
  const [ticketsUnavailable, setTicketsUnavailable] = useState(false);
  const [asking, setAsking] = useState(false);
  const [aiError, setAiError] = useState("");
  const aiRequest = useRef<AbortController | null>(null);
  const conversation = useRef<string | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [ticketBusy, setTicketBusy] = useState(false);
  const [ticketError, setTicketError] = useState("");
  const [ticket, setTicket] = useState("");
  const ticketRequest = useRef<AbortController | null>(null);

  useEffect(() => () => {
    aiRequest.current?.abort();
    ticketRequest.current?.abort();
  }, []);

  async function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const message = question.trim();
    if (!message || aiUnavailable || aiRequest.current) return;
    const controller = new AbortController();
    aiRequest.current = controller;
    setAsking(true);
    setAnswer("");
    setReferences([]);
    setAiError("");
    try {
      const response = await fetch("/api/support/ai", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message, ...(conversation.current ? { conversation: conversation.current } : {}) }),
        signal: controller.signal,
      });
      if (isUnsupported(response.status)) {
        setAiUnavailable(true);
        throw new Error("AI diagnostics are unavailable in Live Mode.");
      }
      if (!response.ok || !response.body) throw new Error(await supportProblem(response, "The diagnostics assistant is temporarily unavailable."));
      const refs: Reference[] = [];
      let reply = "";
      let nextConversation = conversation.current;
      let finished = false;
      for await (const { name, data } of supportFrames(response.body)) {
        if (name === "start") {
          if (typeof data.conversation === "string") nextConversation = data.conversation;
          if (Array.isArray(data.references)) {
            for (const ref of data.references) {
              if (!ref || typeof ref.title !== "string" || typeof ref.url !== "string") continue;
              const url = safeSupportHref(ref.url);
              if (url) refs.push({ title: ref.title, url });
            }
          }
        } else if (name === "delta" && typeof data.text === "string") {
          reply += data.text;
        } else if (name === "error") {
          throw new Error(typeof data.detail === "string" ? data.detail : "The assistant could not answer.");
        } else if (name === "done" && typeof data.id === "string") {
          finished = true;
          break;
        }
      }
      if (!finished || !reply.trim()) throw new Error("No complete answer was received. Please try again.");
      conversation.current = nextConversation;
      setAnswer(reply);
      setReferences(refs);
      setQuestion("");
    } catch (error) {
      if (!controller.signal.aborted) setAiError(error instanceof Error ? error.message : "The assistant could not answer.");
    } finally {
      aiRequest.current = null;
      if (!controller.signal.aborted) setAsking(false);
    }
  }

  async function createTicket(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (ticketsUnavailable || ticketRequest.current) return;
    const fields = new FormData(event.currentTarget);
    const subject = String(fields.get("subject") ?? "").trim();
    const description = String(fields.get("description") ?? "").trim();
    setTicketError("");
    if (subject.length < 5 || description.length < 15) {
      setTicketError("Enter at least 5 characters for the subject and 15 for the description.");
      return;
    }
    const controller = new AbortController();
    ticketRequest.current = controller;
    setTicketBusy(true);
    try {
      const response = await fetch("/api/support/tickets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ subject, description, category: "other" }),
        signal: controller.signal,
      });
      if (isUnsupported(response.status)) {
        setTicketsUnavailable(true);
        throw new Error("Creating a support ticket is unavailable in Live Mode.");
      }
      if (!response.ok) throw new Error(await supportProblem(response, "Could not send your support ticket."));
      const data = await response.json();
      if (typeof data.reference !== "string" || !data.reference.trim()) {
        throw new Error("Support did not confirm a ticket reference. Check with support before resubmitting.");
      }
      setTicket(data.reference);
      setShowForm(false);
    } catch (error) {
      if (!controller.signal.aborted) setTicketError(error instanceof Error ? error.message : "Could not send your support ticket.");
    } finally {
      ticketRequest.current = null;
      if (!controller.signal.aborted) setTicketBusy(false);
    }
  }

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
      <section className={panel + " lg:col-span-2"} aria-labelledby="diagnostics-title">
        <h2 id="diagnostics-title" className="flex items-center gap-2 text-sm font-semibold">
          <Sparkles className="size-4 text-indigo-500 [html[data-theme=dark]_&]:text-indigo-400" aria-hidden="true" />
          Hookstride AI Diagnostics Assistant
        </h2>
        <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3.5 text-xs leading-relaxed [html[data-theme=dark]_&]:border-zinc-800 [html[data-theme=dark]_&]:bg-[#09090b] [html[data-theme=dark]_&]:text-zinc-300" role="status">
          {asking ? "Checking your question…" : answer ? <SupportMarkdown content={answer} /> : "Ask about delivery errors, auto-replay policies, or HMAC verification."}
        </div>
        {references.length > 0 && <ul aria-label="References" className="space-y-1 text-xs">
          {references.map(({ title, url }, index) => <li key={index}><a className="underline" href={url} target="_blank" rel="noopener noreferrer">{title} ↗</a></li>)}
        </ul>}
        {aiError && <p role="alert" className="text-xs text-red-700 [html[data-theme=dark]_&]:text-red-300">{aiError}</p>}
        <form onSubmit={ask} className="flex flex-wrap gap-2">
          <label htmlFor="dashboard-support-question" className="sr-only">Diagnostic question</label>
          <input id="dashboard-support-question" type="text" value={question} onChange={event => setQuestion(event.target.value)} required maxLength={1200} disabled={asking || aiUnavailable} placeholder="Ask about delivery errors, auto-replay policies, HMAC verification…" className={field + " flex-1"} />
          <button type="submit" disabled={asking || aiUnavailable} className={primary}>Ask AI</button>
        </form>
        <p className="text-xs text-zinc-600 [html[data-theme=dark]_&]:text-zinc-400">Don’t include API keys, signing secrets, or sensitive payloads.</p>
      </section>
      <section className={panel} aria-labelledby="support-ticket-title">
        <h2 id="support-ticket-title" className="text-sm font-semibold">Escalate to Human Engineering</h2>
        <p className="text-xs leading-relaxed text-zinc-600 [html[data-theme=dark]_&]:text-zinc-400">Need help with outage recovery, billing reconciliation, or high-volume onboarding?</p>
        {!showForm && <button type="button" className={secondary} disabled={ticketsUnavailable} onClick={() => { setTicket(""); setShowForm(true); }}>Create Support Ticket</button>}
        {!showForm && ticketsUnavailable && <p role="status" className="text-xs">Unavailable in Live Mode</p>}
        {showForm && <form onSubmit={createTicket} className="space-y-3">
          <label className="block space-y-1 text-xs">Subject<input autoFocus className={field + " block w-full"} name="subject" required minLength={5} maxLength={160} disabled={ticketBusy} /></label>
          <label className="block space-y-1 text-xs">What happened?<textarea className={field + " block w-full"} name="description" required minLength={15} maxLength={4000} rows={4} disabled={ticketBusy} /></label>
          {ticketError && <p role="alert" className="text-xs text-red-700 [html[data-theme=dark]_&]:text-red-300">{ticketError}</p>}
          <div className="flex flex-wrap gap-3">
            <button type="submit" disabled={ticketBusy || ticketsUnavailable} className={primary}>{ticketBusy ? "Sending…" : "Send ticket"}</button>
            <button type="button" disabled={ticketBusy} className="text-xs underline" onClick={() => { setShowForm(false); setTicketError(""); }}>Cancel</button>
          </div>
        </form>}
        {ticket && <p role="status" className="break-words text-xs">Support ticket created. Reference: <strong>{ticket}</strong></p>}
        <p className="flex flex-wrap gap-3 text-xs">
          <a href="/docs" target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 underline">API docs <ExternalLink aria-label="opens in a new tab" className="size-3" /></a>
          <a href="/docs#quickstart" target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 underline">Quickstart <ExternalLink aria-label="opens in a new tab" className="size-3" /></a>
        </p>
      </section>
    </div>
  );
}
