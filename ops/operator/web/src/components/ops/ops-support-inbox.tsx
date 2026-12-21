"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { CANNED_REPLIES } from "./ops-preview-data";
import { Panel, StatusPill, TICKET_STATUS_META } from "./ops-primitives";
import type { SupportThread, TicketPriority, TicketStatus } from "./ops-types";


export function OpsSupportInbox({
  threads,
  onSelectThread,
  onClaim,
  onSendMessage,
  onChangePriority,
  onToggleResolve,
  onJumpWorkspace,
  onJumpDelivery,
}: {
  threads: SupportThread[];
  onSelectThread: (id: string) => void;
  onClaim: (id: string) => void;
  onSendMessage: (
    id: string,
    body: string,
    isNote: boolean,
    emailIfOffline: boolean,
  ) => void;
  onChangePriority: (id: string, priority: TicketPriority) => void;
  onToggleResolve: (id: string) => void;
  onJumpWorkspace: (slug: string) => void;
  onJumpDelivery: () => void;
}) {
  const [selectedId, setSelectedId] = useState<string>(threads[0]?.id ?? "");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<"all" | TicketStatus>("all");
  const [priorityFilter, setPriorityFilter] = useState<"all" | TicketPriority>(
    "all",
  );
  const [composerMode, setComposerMode] = useState<"reply" | "note">("reply");
  const [draft, setDraft] = useState("");
  const [emailFallback, setEmailFallback] = useState(true);
  const [showContract, setShowContract] = useState(false);
  const [showUserPreview, setShowUserPreview] = useState(false);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return threads.filter((t) => {
      if (statusFilter !== "all" && t.status !== statusFilter) return false;
      if (priorityFilter !== "all" && t.priority !== priorityFilter)
        return false;
      if (
        q &&
        !`${t.id} ${t.ws} ${t.userName} ${t.subject}`.toLowerCase().includes(q)
      )
        return false;
      return true;
    });
  }, [threads, search, statusFilter, priorityFilter]);

  const active =
    threads.find((t) => t.id === selectedId) ?? filtered[0] ?? threads[0];

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({
      behavior: "smooth",
      block: "end",
    });
  }, [active?.id, active?.messages.length]);

  const handleSend = () => {
    if (!active || !draft.trim()) return;
    onSendMessage(
      active.id,
      draft.trim(),
      composerMode === "note",
      emailFallback,
    );
    setDraft("");
  };

  const isNote = composerMode === "note";

  return (
    <div className="grid gap-3.5">
      <div className="flex flex-wrap items-center justify-between gap-2.5 rounded-xl border border-indigo-500/35 bg-indigo-500/12 px-3.5 py-2.5 text-xs text-orange-100">
        <span>
          Two-way Support Inbox — claim an{" "}
          <code className="font-mono">awaiting_human</code> handoff, reply or
          leave an internal note, and preview the customer widget live.
        </span>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => setShowContract((v) => !v)}
            className="rounded-md border border-zinc-700 bg-zinc-900 px-2.5 py-1 text-[11px] font-medium text-zinc-200 hover:bg-zinc-800"
          >
            {showContract ? "Hide API contract" : "Backend API contract"}
          </button>
          <button
            type="button"
            onClick={() => setShowUserPreview(true)}
            className="rounded-md bg-orange-500 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-orange-400"
          >
            Preview user widget
          </button>
        </div>
      </div>

      {showContract && (
        <Panel className="p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h3 className="m-0 text-xs font-semibold text-zinc-100">
              Support API Endpoints (proxy via{" "}
              <code className="font-mono">ops/operator/worker.mjs</code>)
            </h3>
            <StatusPill tone="indigo">
              Allow POST/PATCH on /api/support/* only
            </StatusPill>
          </div>
          <div className="grid gap-2.5 md:grid-cols-2">
            {[
              [
                "GET /internal/operator/support/",
                "text-emerald-300",
                "Filter by status, priority, and q. Returns unread counts & preview.",
              ],
              [
                "GET /internal/operator/support/{id}/",
                "text-emerald-300",
                "Ordered messages[] (user|bot|agent|system, is_internal_note) + workspace context.",
              ],
              [
                "POST /internal/operator/support/{id}/reply/",
                "text-amber-300",
                "Body: { body, is_internal_note, notify_email_if_offline }. Auto-claims if unassigned.",
              ],
              [
                "PATCH /internal/operator/support/{id}/",
                "text-amber-300",
                "Body: { status, priority, assigned_to }. Writes system event & Audit Log entry.",
              ],
            ].map(([route, color, desc]) => (
              <div
                key={route}
                className="grid gap-1 rounded-lg border border-zinc-800 bg-[#09090b] p-3 text-xs"
              >
                <code className={`font-mono ${color}`}>{route}</code>
                <span className="text-zinc-400">{desc}</span>
              </div>
            ))}
          </div>
        </Panel>
      )}

      <div className="grid min-h-[640px] grid-cols-1 overflow-hidden rounded-xl border border-zinc-800 bg-[#111113] lg:grid-cols-[290px_minmax(0,1fr)] xl:grid-cols-[300px_minmax(0,1fr)_280px]">
        {/* Left Queue */}
        <div className="flex flex-col border-b border-zinc-800 bg-[#0c0c0e] lg:border-b-0 lg:border-r">
          <div className="grid gap-2 border-b border-zinc-800 p-3">
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search ref, workspace, user..."
              className="w-full rounded-lg border border-zinc-800 bg-[#09090b] px-2.5 py-1.5 font-mono text-xs text-zinc-100 placeholder:text-zinc-500 focus:border-orange-500 focus:outline-none"
            />
            <div className="flex flex-wrap gap-1">
              {(
                [
                  ["all", "All"],
                  ["awaiting_human", "Handoff"],
                  ["open", "Open"],
                  ["waiting_on_user", "Waiting"],
                  ["resolved", "Resolved"],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setStatusFilter(key)}
                  className={`rounded-full border px-2 py-0.5 font-mono text-[10.5px] transition ${
                    statusFilter === key
                      ? "border-orange-500/40 bg-indigo-500/15 text-orange-200"
                      : "border-zinc-800 bg-zinc-900 text-zinc-400 hover:text-zinc-200"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
            <select
              value={priorityFilter}
              onChange={(e) =>
                setPriorityFilter(e.target.value as "all" | TicketPriority)
              }
              className="w-full rounded-lg border border-zinc-800 bg-[#09090b] px-2.5 py-1.5 text-xs text-zinc-200 focus:border-orange-500 focus:outline-none"
            >
              <option value="all">All priorities</option>
              <option value="urgent">Urgent</option>
              <option value="high">High</option>
              <option value="normal">Normal</option>
            </select>
          </div>

          <div className="max-h-75 flex-1 overflow-y-auto lg:max-h-140">
            {filtered.length === 0 ? (
              <div className="p-4 text-xs text-zinc-500">
                No conversations match these filters.
              </div>
            ) : (
              filtered.map((t) => {
                const isSel = active?.id === t.id;
                const last = t.messages[t.messages.length - 1];
                const meta = TICKET_STATUS_META[t.status];
                return (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => {
                      setSelectedId(t.id);
                      if (t.unread) onSelectThread(t.id);
                    }}
                    className={`grid w-full gap-1 border-b border-zinc-800/70 p-3 text-left transition ${
                      isSel
                        ? "bg-indigo-500/12 shadow-[inset_3px_0_0_#6366f1]"
                        : "hover:bg-zinc-900/70"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="flex items-center gap-1.5 font-mono text-[11px] text-zinc-400">
                        {t.unread && (
                          <span className="h-1.5 w-1.5 rounded-full bg-indigo-400" />
                        )}
                        {t.id}
                      </span>
                      <StatusPill tone={meta.tone}>{meta.label}</StatusPill>
                    </div>
                    <div className="truncate text-xs font-semibold text-zinc-100">
                      {t.subject}
                    </div>
                    <div className="truncate text-[11.5px] text-zinc-400">
                      {last?.body ?? ""}
                    </div>
                    <div className="flex items-center justify-between gap-2 text-[11px] text-zinc-500">
                      <span className="truncate">
                        {t.ws} · {t.userName}
                      </span>
                      <span className="font-mono">{t.age}</span>
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </div>

        {/* Center Conversation */}
        {active && (
          <div className="flex min-w-0 flex-col bg-[#09090b]">
            <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-zinc-800 bg-[#111113] px-4 py-3">
              <div className="grid min-w-0 gap-0.5">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-semibold text-zinc-100">
                    {active.subject}
                  </span>
                  <StatusPill>{active.id}</StatusPill>
                  <StatusPill tone={TICKET_STATUS_META[active.status].tone}>
                    {TICKET_STATUS_META[active.status].label}
                  </StatusPill>
                </div>
                <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-zinc-400">
                  <span
                    className={`h-2 w-2 rounded-full ${active.userOnline ? "bg-emerald-400" : "bg-amber-400"}`}
                  />
                  <span>
                    {active.userName} (
                    {active.userOnline
                      ? "Online · polling"
                      : "Offline · email fallback"}
                    )
                  </span>
                  <span>·</span>
                  <span>
                    {active.assignedTo
                      ? `Assigned to ${active.assignedTo}`
                      : "Unassigned (bot active on widget)"}
                  </span>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                <select
                  aria-label="Ticket priority"
                  value={active.priority}
                  onChange={(e) =>
                    onChangePriority(
                      active.id,
                      e.target.value as TicketPriority,
                    )
                  }
                  className="rounded-md border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-200 focus:border-orange-500 focus:outline-none"
                >
                  <option value="urgent">Urgent</option>
                  <option value="high">High</option>
                  <option value="normal">Normal</option>
                </select>
                {!active.assignedTo && active.status !== "resolved" && (
                  <button
                    type="button"
                    onClick={() => onClaim(active.id)}
                    className="rounded-md bg-orange-500 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-orange-400"
                  >
                    Claim thread
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => onToggleResolve(active.id)}
                  className={`rounded-md border px-2.5 py-1 text-[11px] font-medium ${
                    active.status === "resolved"
                      ? "border-zinc-700 bg-zinc-900 text-zinc-200 hover:bg-zinc-800"
                      : "border-emerald-500/35 bg-emerald-500/12 text-emerald-300 hover:bg-emerald-500/20"
                  }`}
                >
                  {active.status === "resolved" ? "Reopen" : "Resolve"}
                </button>
              </div>
            </div>

            {active.status === "awaiting_human" && (
              <div className="mx-4 mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/30 bg-amber-500/12 px-3 py-2 text-xs text-amber-200">
                <span>
                  Customer is waiting on a human handoff. Claiming switches
                  their widget header from Hookstride Assistant to your name.
                </span>
                <button
                  type="button"
                  onClick={() => onClaim(active.id)}
                  className="rounded-md border border-amber-500/40 bg-amber-500/20 px-2.5 py-1 text-[11px] font-medium text-amber-100 hover:bg-amber-500/30"
                >
                  Claim now
                </button>
              </div>
            )}

            <div className="flex max-h-105 flex-1 flex-col gap-3 overflow-y-auto p-4">
              {active.messages.map((m) => {
                if (m.sender === "system") {
                  return (
                    <div
                      key={m.id}
                      className="mx-auto rounded-full border border-zinc-800 bg-[#111113] px-3 py-1 font-mono text-[11px] text-zinc-400"
                    >
                      {m.body}
                    </div>
                  );
                }
                if (m.sender === "note") {
                  return (
                    <div
                      key={m.id}
                      className="grid gap-1 rounded-lg border border-dashed border-amber-500/35 bg-amber-500/10 p-3 text-xs text-amber-100"
                    >
                      <div className="flex justify-between font-mono text-[10px] uppercase tracking-wider text-amber-300">
                        <span>Internal note · Hidden from customer</span>
                        <span>{m.time}</span>
                      </div>
                      <p className="m-0 whitespace-pre-wrap leading-relaxed">
                        {m.body}
                      </p>
                    </div>
                  );
                }
                const isAgent = m.sender === "agent";
                const initials =
                  m.sender === "bot"
                    ? "HA"
                    : isAgent
                      ? "OP"
                      : active.userName
                          .split(" ")
                          .map((p) => p[0])
                          .join("")
                          .slice(0, 2);

                return (
                  <div
                    key={m.id}
                    className={`flex max-w-[85%] gap-2.5 ${isAgent ? "ml-auto flex-row-reverse" : ""}`}
                  >
                    <div
                      className={`grid h-7 w-7 shrink-0 place-items-center rounded-lg border font-mono text-[10px] font-bold ${
                        m.sender === "bot"
                          ? "border-orange-500/40 bg-indigo-500/15 text-orange-200"
                          : isAgent
                            ? "border-indigo-500 bg-orange-500 text-white"
                            : "border-zinc-700 bg-zinc-800 text-zinc-200"
                      }`}
                    >
                      {initials}
                    </div>
                    <div className="grid gap-1">
                      <div
                        className={`flex items-center gap-1.5 text-[11px] text-zinc-500 ${isAgent ? "justify-end" : ""}`}
                      >
                        <span className="font-semibold text-zinc-300">
                          {m.name}
                        </span>
                        <span className="font-mono">{m.time}</span>
                      </div>
                      <div
                        className={`whitespace-pre-wrap wrap-break-word rounded-xl border px-3 py-2 text-[13px] leading-relaxed ${
                          m.sender === "bot"
                            ? "border-orange-500/30 bg-orange-500/10 text-zinc-100"
                            : isAgent
                              ? "border-indigo-500 bg-orange-500 text-white"
                              : "border-zinc-800 bg-[#111113] text-zinc-200"
                        }`}
                      >
                        {m.body}
                      </div>
                    </div>
                  </div>
                );
              })}
              <div ref={messagesEndRef} />
            </div>

            <div
              className={`grid gap-2 border-t p-3.5 ${isNote ? "border-amber-500/30 bg-amber-500/5" : "border-zinc-800 bg-[#111113]"}`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="inline-flex rounded-lg border border-zinc-800 bg-[#09090b] p-0.5">
                  <button
                    type="button"
                    onClick={() => setComposerMode("reply")}
                    className={`rounded-md px-2.5 py-1 text-[11px] font-medium ${!isNote ? "bg-indigo-500/20 text-orange-200" : "text-zinc-400"}`}
                  >
                    Reply to user
                  </button>
                  <button
                    type="button"
                    onClick={() => setComposerMode("note")}
                    className={`rounded-md px-2.5 py-1 text-[11px] font-medium ${isNote ? "bg-amber-500/20 text-amber-300" : "text-zinc-400"}`}
                  >
                    Internal note
                  </button>
                </div>
                <div className="flex flex-wrap gap-1">
                  {CANNED_REPLIES.map((c) => (
                    <button
                      key={c.label}
                      type="button"
                      title={c.text}
                      onClick={() =>
                        setDraft((prev) =>
                          prev ? `${prev}\n${c.text}` : c.text,
                        )
                      }
                      className="rounded-md border border-zinc-700 bg-zinc-900 px-2 py-0.5 text-[11px] text-zinc-300 hover:bg-zinc-800"
                    >
                      {c.label}
                    </button>
                  ))}
                </div>
              </div>

              <textarea
                rows={3}
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
                    e.preventDefault();
                    handleSend();
                  }
                }}
                placeholder={
                  isNote
                    ? "Private operator note... (Ctrl+Enter to save)"
                    : "Write a reply to the customer... (Ctrl+Enter to send)"
                }
                className="w-full resize-y rounded-lg border border-zinc-800 bg-[#09090b] p-2.5 text-[13px] text-zinc-100 placeholder:text-zinc-500 focus:border-orange-500 focus:outline-none"
              />

              <div className="flex flex-wrap items-center justify-between gap-2 text-[11.5px] text-zinc-400">
                {!isNote ? (
                  <label className="inline-flex cursor-pointer items-center gap-1.5">
                    <input
                      type="checkbox"
                      checked={emailFallback}
                      onChange={(e) => setEmailFallback(e.target.checked)}
                      className="accent-indigo-500"
                    />
                    <span>
                      {active.userOnline
                        ? "Email user if they leave before reading"
                        : `Also send email notification to ${active.userEmail}`}
                    </span>
                  </label>
                ) : (
                  <span className="font-mono text-[11px] text-amber-300">
                    Hidden from customer
                  </span>
                )}
                <button
                  type="button"
                  onClick={handleSend}
                  disabled={!draft.trim()}
                  className={`rounded-lg px-3.5 py-1.5 text-xs font-medium disabled:opacity-40 ${
                    isNote
                      ? "border border-amber-500/40 bg-amber-500/20 text-amber-200 hover:bg-amber-500/30"
                      : "bg-orange-500 text-white hover:bg-orange-400"
                  }`}
                >
                  {isNote ? "Save note" : "Send reply"}
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Right Context Rail */}
        {active && (
          <div className="grid content-start gap-3 border-t border-zinc-800 bg-[#0c0c0e] p-3.5 lg:col-span-2 lg:grid-cols-3 lg:border-l-0 xl:col-span-1 xl:grid-cols-1 xl:border-l xl:border-t-0">
            <div className="grid gap-2 rounded-lg border border-zinc-800 bg-[#111113] p-3 text-xs">
              <span className="font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                Account &amp; Presence
              </span>
              <div className="flex justify-between gap-2">
                <span className="text-zinc-400">User</span>
                <span className="font-mono text-zinc-200">
                  {active.userName}
                </span>
              </div>
              <div className="flex justify-between gap-2">
                <span className="text-zinc-400">Email</span>
                <span className="truncate font-mono text-zinc-200">
                  {active.userEmail}
                </span>
              </div>
              <div className="flex justify-between gap-2">
                <span className="text-zinc-400">Presence</span>
                <span className="font-mono text-zinc-200">
                  {active.userOnline ? "Active tab" : "Offline (email)"}
                </span>
              </div>
              <div className="flex justify-between gap-2">
                <span className="text-zinc-400">Assigned</span>
                <span className="font-mono text-zinc-200">
                  {active.assignedTo ?? "Unassigned"}
                </span>
              </div>
            </div>

            <div className="grid gap-2 rounded-lg border border-zinc-800 bg-[#111113] p-3 text-xs">
              <span className="font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                Workspace Snapshot
              </span>
              <div className="flex justify-between gap-2">
                <span className="text-zinc-400">Name</span>
                <span className="font-mono text-zinc-200">{active.ws}</span>
              </div>
              <div className="flex justify-between gap-2">
                <span className="text-zinc-400">Plan</span>
                <span className="font-mono text-zinc-200">
                  {active.plan.toUpperCase()}
                </span>
              </div>
              <div className="flex justify-between gap-2">
                <span className="text-zinc-400">Quota used</span>
                <span className="font-mono text-zinc-200">
                  {active.quotaPct}%
                </span>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-zinc-800">
                <div
                  className={`h-full rounded-full ${active.quotaPct >= 90 ? "bg-rose-400" : active.quotaPct >= 75 ? "bg-amber-400" : "bg-emerald-400"}`}
                  style={{ width: `${active.quotaPct}%` }}
                />
              </div>
              <button
                type="button"
                onClick={() => onJumpWorkspace(active.slug)}
                className="mt-1 rounded-md border border-zinc-700 bg-zinc-900 px-2.5 py-1 text-[11px] font-medium text-zinc-200 hover:bg-zinc-800"
              >
                Inspect workspace →
              </button>
            </div>

            <div className="grid gap-2 rounded-lg border border-zinc-800 bg-[#111113] p-3 text-xs">
              <span className="font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                Auto-attached Webhook Context
              </span>
              {active.recentContext.map((ctx) => (
                <div
                  key={ctx.label}
                  className="grid gap-0.5 rounded-md border border-zinc-800/80 bg-[#09090b] p-2"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-[11px] font-semibold text-zinc-200">
                      {ctx.label}
                    </span>
                    <StatusPill tone={ctx.tone}>
                      {ctx.tone === "emerald"
                        ? "ok"
                        : ctx.tone === "rose"
                          ? "alert"
                          : "warn"}
                    </StatusPill>
                  </div>
                  <span className="text-[11px] text-zinc-400">
                    {ctx.detail}
                  </span>
                </div>
              ))}
              <button
                type="button"
                onClick={onJumpDelivery}
                className="mt-1 rounded-md border border-zinc-700 bg-zinc-900 px-2.5 py-1 text-[11px] font-medium text-zinc-200 hover:bg-zinc-800"
              >
                Open Delivery &amp; Polling →
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Customer Widget Preview Modal */}
      {showUserPreview && active && (
        <div
          className="fixed inset-0 z-50 grid place-items-center bg-black/70 p-4"
          onClick={(e) => {
            if (e.target === e.currentTarget) setShowUserPreview(false);
          }}
        >
          <div className="grid w-full max-w-md gap-3.5 rounded-2xl border border-zinc-800 bg-[#111113] p-4 shadow-2xl">
            <div className="flex items-start justify-between gap-2">
              <div>
                <h4 className="m-0 text-sm font-semibold text-zinc-100">
                  Customer-side widget preview
                </h4>
                <p className="m-0 text-xs text-zinc-400">
                  Live mirror of what {active.userName} sees on{" "}
                  <code className="font-mono">
                    hookstride.com/dashboard/support
                  </code>
                  .
                </p>
              </div>
              <button
                type="button"
                onClick={() => setShowUserPreview(false)}
                className="rounded-md border border-zinc-700 bg-zinc-900 px-2.5 py-1 text-xs text-zinc-200 hover:bg-zinc-800"
              >
                Close
              </button>
            </div>

            <div className="overflow-hidden rounded-xl border border-zinc-700 bg-white text-zinc-900 shadow-lg">
              <div className="flex items-center justify-between border-b border-zinc-200 px-3.5 py-2.5 text-sm font-bold">
                <span>{active.assignedTo ?? "Hookstride Assistant"}</span>
                <span
                  className={`text-[11px] font-semibold ${active.status === "resolved" ? "text-emerald-600" : "text-indigo-600"}`}
                >
                  {active.status === "resolved" ? "Resolved" : "Active"}
                </span>
              </div>
              <div className="grid max-h-72 gap-2 overflow-y-auto bg-zinc-50 p-3.5 text-xs">
                {active.messages
                  .filter((m) => m.sender !== "note" && m.sender !== "system")
                  .map((m) => (
                    <div
                      key={m.id}
                      className={`max-w-[85%] rounded-xl px-3 py-2 leading-relaxed ${
                        m.sender === "user"
                          ? "justify-self-end bg-zinc-200 text-zinc-900"
                          : "justify-self-start border border-zinc-200 bg-white text-zinc-800"
                      }`}
                    >
                      {m.body}
                    </div>
                  ))}
                {active.status === "awaiting_human" && (
                  <div className="rounded-lg border border-blue-200 bg-blue-50 px-3 py-2 text-center text-[11.5px] text-blue-700">
                    We are currently working to connect you with a
                    representative. Feel free to close this tab — we&apos;ll
                    email you when we reply!
                  </div>
                )}
                {active.status === "resolved" && (
                  <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-center text-[11.5px] text-emerald-700">
                    This conversation was marked resolved.
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
