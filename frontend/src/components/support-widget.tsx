"use client";

import React, { useState } from "react";
import { History, MessageSquare, ShieldAlert, X } from "lucide-react";
import { HumanSupportThread } from "@/components/human-support-thread";

type DrawerMode = "ai" | "history" | "human";
type ChatMessage = { id: string; role: "user" | "ai"; text: string };

const QUICK_PROMPTS = [
  "Diagnose 402 credit exhaustion",
  "Verify v1 HMAC-SHA256 signature",
  "Replay DLQ event safely",
] as const;

const HANDOFF_REQUEST_RE =
  /\b(talk to a (human|person|engineer)|human support|escalate|open a ticket|speak to someone|real agent)\b/i;

function shouldAutoHandoff(text: string): boolean {
  return HANDOFF_REQUEST_RE.test(text);
}

function buildTranscriptSummary(items: ChatMessage[]): string {
  return items
    .map((m) => `${m.role === "user" ? "User" : "AI"}: ${m.text}`)
    .join("\n")
    .slice(0, 4000);
}

export function HookstrideSupportWidget({
  initialTicket = "",
}: {
  initialTicket?: string;
}) {
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<DrawerMode>("ai");
  const [prompt, setPrompt] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [handoffTicketId, setHandoffTicketId] = useState(initialTicket);
  const [handoffDraft, setHandoffDraft] = useState("");
  const [handoffError, setHandoffError] = useState("");
  const [escalating, setEscalating] = useState(false);

  async function createHandoffTicket(
    latestUserText: string,
    conversation: ChatMessage[],
  ) {
    setEscalating(true);
    setHandoffError("");
    const transcript = buildTranscriptSummary(conversation);

    try {
      const response = await fetch("/api/support/tickets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          subject: latestUserText.slice(0, 140),
          description: transcript || latestUserText,
          source: "ai_widget_auto_handoff",
          transcript: conversation.map((m) => ({
            role: m.role === "user" ? "user" : "assistant",
            content: m.text,
          })),
        }),
      });

      if (!response.ok) {
        const data = (await response.json().catch(() => ({}))) as {
          detail?: string;
        };
        throw new Error(data.detail || "Could not open a support ticket.");
      }

      const data = (await response.json()) as {
        id?: string;
        ticket_id?: string;
        reference?: string;
      };
      const ticketId = data.id || data.ticket_id || data.reference || "";

      if (ticketId) {
        setHandoffTicketId(ticketId);
      }
      setHandoffDraft("");
      setMode("human");
    } catch (err) {
      setHandoffDraft(transcript || latestUserText);
      setHandoffError(
        err instanceof Error
          ? `${err.message} Your draft is preserved below.`
          : "Automatic handoff failed. Your draft is preserved below.",
      );
      setMode("human");
    } finally {
      setEscalating(false);
    }
  }

  async function sendPrompt(text: string) {
    const trimmed = text.trim();
    if (!trimmed || escalating) return;

    const userMsg: ChatMessage = {
      id: crypto.randomUUID(),
      role: "user",
      text: trimmed,
    };
    const nextConversation = [...messages, userMsg];
    setMessages(nextConversation);
    setPrompt("");
    setHandoffError("");

    if (shouldAutoHandoff(trimmed)) {
      const handoffStatus: ChatMessage = {
        id: crypto.randomUUID(),
        role: "ai",
        text: "Opening a support ticket and attaching this transcript for a Hookstride engineer…",
      };
      const withStatus = [...nextConversation, handoffStatus];
      setMessages(withStatus);
      await createHandoffTicket(trimmed, nextConversation);
      return;
    }

    setMessages([
      ...nextConversation,
      {
        id: crypto.randomUUID(),
        role: "ai",
        text: "Checked docs & delivery rules: verify raw-body HMAC signatures before JSON parsing, check Idempotency-Key on 409s, or ask to speak with an engineer to escalate automatically.",
      },
    ]);
  }

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="fixed bottom-5 right-5 z-50 inline-flex items-center gap-2 rounded-xl border border-zinc-700/90 bg-[#111114]/95 px-4 py-2.5 text-sm font-medium text-zinc-100 shadow-2xl backdrop-blur transition hover:border-indigo-500/60 hover:bg-[#16161b] cursor-pointer"
      >
        <MessageSquare className="h-4 w-4 text-orange-400" />
        Support
      </button>
    );
  }

  return (
    <aside
      aria-label="Hookstride Support"
      className="fixed bottom-5 right-5 z-50 flex h-[min(620px,calc(100dvh-2.5rem))] w-[min(420px,calc(100vw-2.5rem))] flex-col overflow-hidden rounded-2xl border border-zinc-800 bg-[#111114] text-zinc-100 shadow-2xl"
    >
      <header className="flex items-center justify-between border-b border-zinc-800 bg-[#0d0d10] px-4 py-3">
        <div>
          <div className="text-sm font-semibold tracking-tight text-zinc-50">
            Hookstride Support
          </div>
          <div className="font-mono text-[11px] text-zinc-400">
            {mode === "human"
              ? "Engineer escalation"
              : mode === "history"
                ? "Ticket history"
                : "AI assistant · auto-handoff"}
          </div>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setMode(mode === "history" ? "ai" : "history")}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs cursor-pointer ${
              mode === "history"
                ? "border-orange-500/50 bg-indigo-500/15 text-orange-200"
                : "border-zinc-800 bg-[#111114] text-zinc-300 hover:border-zinc-700"
            }`}
          >
            <History className="h-3.5 w-3.5" />
            History
          </button>
          <button
            type="button"
            aria-label="Close support drawer"
            onClick={() => setOpen(false)}
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-zinc-800 bg-[#111114] text-zinc-400 hover:border-zinc-700 hover:text-zinc-100 cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </header>

      <div className="flex-1 space-y-3 overflow-y-auto p-4">
        {mode === "ai" && (
          <>
            <div className="rounded-xl border border-zinc-800 bg-[#09090b] p-3.5 text-xs leading-relaxed text-zinc-400">
              <div className="flex items-center gap-1.5 font-medium text-zinc-200">
                <ShieldAlert className="h-3.5 w-3.5 text-amber-400" />
                Never paste API keys, signing secrets, or OTP codes.
              </div>
              <p className="mt-1">
                Ask for diagnostics or say you want to speak with an engineer to
                open a ticket automatically.
              </p>
            </div>

            <div className="flex flex-wrap gap-1.5">
              {QUICK_PROMPTS.map((item) => (
                <button
                  key={item}
                  type="button"
                  disabled={escalating}
                  onClick={() => void sendPrompt(item)}
                  className="rounded-lg border border-zinc-800 bg-[#09090b] px-2.5 py-1.5 text-left font-mono text-[11px] text-zinc-300 hover:border-orange-500/50 disabled:opacity-50 cursor-pointer"
                >
                  {item}
                </button>
              ))}
            </div>

            <div className="space-y-2.5">
              {messages.map((m) => (
                <div
                  key={m.id}
                  className={`rounded-xl border p-3 text-xs leading-relaxed ${
                    m.role === "user"
                      ? "ml-6 border-orange-500/40 bg-orange-500/10 text-orange-100"
                      : "mr-4 border-zinc-800 bg-[#09090b] text-zinc-300"
                  }`}
                >
                  <div className="mb-1 font-mono text-[10px] uppercase text-zinc-500">
                    {m.role === "user" ? "You" : "Hookstride AI"}
                  </div>
                  {m.text}
                </div>
              ))}
            </div>
          </>
        )}

        {(mode === "human" || mode === "history") && (
          <div className="space-y-3">
            {handoffError ? (
              <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-2.5 text-xs text-rose-200">
                {handoffError}
              </div>
            ) : (
              <div className="rounded-xl border border-orange-500/30 bg-orange-500/10 px-3 py-2.5 text-xs text-orange-200">
                {mode === "history"
                  ? "Showing your workspace tickets and prior escalations."
                  : handoffTicketId
                    ? `Ticket ${handoffTicketId} created with your AI transcript attached.`
                    : "Connected to the support thread."}
              </div>
            )}

            <HumanSupportThread
              initialTicket={mode === "history" ? "" : handoffTicketId}
              initialDraft={handoffDraft}
              onBack={() => setMode("ai")}
            />
          </div>
        )}
      </div>

      {mode === "ai" && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void sendPrompt(prompt);
          }}
          className="border-t border-zinc-800 bg-[#0d0d10] p-3"
        >
          <div className="flex items-center gap-2">
            <input
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              disabled={escalating}
              placeholder="Ask about delivery, or say 'talk to an engineer'..."
              className="h-10 flex-1 rounded-xl border border-zinc-800 bg-[#09090b] px-3 text-xs text-zinc-100 placeholder:text-zinc-500 focus:border-orange-500 focus:outline-none disabled:opacity-50"
            />
            <button
              type="submit"
              disabled={escalating || !prompt.trim()}
              className="h-10 rounded-xl bg-orange-500 px-3.5 text-xs font-semibold text-white hover:bg-orange-400 disabled:opacity-50 cursor-pointer"
            >
              {escalating ? "Opening…" : "Send"}
            </button>
          </div>
        </form>
      )}
    </aside>
  );
}