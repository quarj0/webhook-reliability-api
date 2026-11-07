"use client";

import { FormEvent, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import toast from "react-hot-toast";
import type { TicketSummary } from "@/app/dashboard/support/page";

type Note = { content: string; public: boolean; created_at: string };
type ConversationMessage = { role: string; content: string };
type TicketDetail = {
  reference: string; email: string; subject: string; description: string;
  category: string; priority: string; status: string;
  notes: Note[]; conversation: ConversationMessage[];
};

const statusNames: Record<string, string> = {
  open: "Open", in_progress: "In progress", resolved: "Resolved", closed: "Closed",
};
const categoryNames: Record<string, string> = {
  technical: "Technical", billing: "Billing", refund: "Refund",
  dispute: "Dispute", security: "Security", account: "Account", other: "Other",
};

export function SupportTicketManager({ tickets }: { tickets: TicketSummary[] }) {
  const router = useRouter();
  const [filter, setFilter] = useState("all");
  const [selected, setSelected] = useState<string>("");
  const [detail, setDetail] = useState<TicketDetail | null>(null);
  const [detailFor, setDetailFor] = useState("");
  const latestRequest = useRef(0);
  const [status, setStatus] = useState("open");
  const [note, setNote] = useState("");
  const [reply, setReply] = useState(false);
  const [busy, setBusy] = useState(false);
  const visible = useMemo(
    () => filter === "all" ? tickets : tickets.filter((ticket) => ticket.status === filter),
    [filter, tickets],
  );

  async function inspect(ticketId: string) {
    const version = ++latestRequest.current;
    setSelected(ticketId);
    setDetail(null);
    setDetailFor("");
    try {
      const response = await fetch("/api/support/admin/tickets/" + ticketId, { cache: "no-store" });
      const body = await response.json() as TicketDetail & { detail?: string };
      if (!response.ok) throw new Error(body.detail || "Could not load ticket.");
      if (version !== latestRequest.current) return;
      setDetail(body);
      setDetailFor(ticketId);
      setStatus(body.status);
      setNote("");
      setReply(false);
    } catch (error) {
      if (version !== latestRequest.current) return;
      setSelected("");
      setDetailFor("");
      toast.error(error instanceof Error ? error.message : "Could not load ticket.");
    }
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected || busy || !detail || selected !== detailFor) return;
    setBusy(true);
    try {
      const response = await fetch("/api/support/admin/tickets/" + selected, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status, ...(note.trim() ? { note: note.trim(), reply } : {}) }),
      });
      const data = await response.json() as { detail?: string };
      if (!response.ok) throw new Error(data.detail || "Could not save ticket.");
      toast.success("Ticket updated");
      setNote("");
      await inspect(selected);
      router.refresh();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Could not save ticket.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="support-inbox">
      <div className="support-inbox-toolbar">
        <label>Filter status{" "}
          <select value={filter} onChange={(e) => setFilter(e.target.value)}>
            <option value="all">All tickets</option>
            {Object.entries(statusNames).map(([code, label]) =>
              <option key={code} value={code}>{label}</option>)}
          </select>
        </label>
        <span>{visible.length} ticket{visible.length === 1 ? "" : "s"}</span>
      </div>
      <div className="support-inbox-main">
        <div className="support-inbox-list" role="list" aria-label="Support tickets">
          {!visible.length && <p>No tickets in this view.</p>}
          {visible.map((ticket) => (
            <button type="button" role="listitem" className={"support-inbox-item" + (selected === ticket.id ? " active" : "")}
              onClick={() => inspect(ticket.id)} key={ticket.id}>
              <span>{ticket.reference} · {statusNames[ticket.status] ?? ticket.status}</span>
              <strong>{ticket.subject}</strong>
              <small>{categoryNames[ticket.category] ?? ticket.category} · {ticket.priority}</small>
            </button>
          ))}
        </div>
        <div className="support-inbox-detail">
          {!selected && <p>Select a ticket to inspect its history and respond.</p>}
          {selected && (!detail || selected !== detailFor) && <p>Loading ticket…</p>}
          {detail && selected === detailFor && (
            <>
              <div className="support-inbox-detail-title">
                <span>{detail.reference}</span>
                <h2>{detail.subject}</h2>
                <p>{detail.email} · {categoryNames[detail.category] ?? detail.category}</p>
              </div>
              <h3>Customer request</h3>
              <p className="support-inbox-body">{detail.description}</p>
              {detail.conversation.length > 0 && (
                <section>
                  <h3>Conversation</h3>
                  {detail.conversation.map((message, index) => (
                    <div className="support-inbox-note" key={index}>
                      <strong>{message.role === "assistant" ? "Hookstride Support" : "Customer"}</strong>
                      <p>{message.content}</p>
                    </div>
                  ))}
                </section>
              )}
              {detail.notes.length > 0 && (
                <section>
                  <h3>Responses and internal notes</h3>
                  {detail.notes.map((item, index) => (
                    <div className="support-inbox-note" key={index}>
                      <strong>{item.public ? "Customer reply" : "Internal note"}</strong>
                      <p>{item.content}</p>
                    </div>
                  ))}
                </section>
              )}
              <form className="support-inbox-form" onSubmit={save}>
                <label>Ticket status
                  <select value={status} onChange={(e) => setStatus(e.target.value)}>
                    {Object.entries(statusNames).map(([code, label]) =>
                      <option key={code} value={code}>{label}</option>)}
                  </select>
                </label>
                <label>Message or internal note
                  <textarea value={note} maxLength={4000} rows={4}
                    placeholder="Add a note or reply…" onChange={(e) => setNote(e.target.value)} />
                </label>
                <label className="support-inbox-check">
                  <input type="checkbox" checked={reply} onChange={(e) => setReply(e.target.checked)} />
                  Send this message to the customer
                </label>
                <button type="submit" disabled={busy || (reply && !note.trim())}>
                  {busy ? "Saving…" : "Save update"}
                </button>
              </form>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
