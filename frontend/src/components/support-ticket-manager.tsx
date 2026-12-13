"use client";

import { FormEvent, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import toast from "react-hot-toast";
import {
  ticketsMatchingReference,
  type TicketDetail,
  type TicketSummary,
} from "@/lib/support-ticket";

const statusNames: Record<string, string> = {
  open: "Open",
  in_progress: "In progress",
  resolved: "Resolved",
  closed: "Closed",
};
const categoryNames: Record<string, string> = {
  technical: "Technical",
  billing: "Billing",
  refund: "Refund",
  dispute: "Dispute",
  security: "Security",
  account: "Account",
  other: "Other",
};

export function SupportTicketManager({
  tickets,
  initialNextPage,
  reference,
  invalidReference,
  initialDetail,
}: {
  tickets: TicketSummary[];
  initialNextPage: number | null;
  reference: string | null;
  invalidReference: boolean;
  initialDetail: TicketDetail | null;
}) {
  const router = useRouter();
  const [filter, setFilter] = useState("all");
  const [items, setItems] = useState<TicketSummary[]>(tickets);
  const [nextPage, setNextPage] = useState<number | null>(initialNextPage);
  const [listLoading, setListLoading] = useState(false);
  const listVersion = useRef(0);
  const initialId = initialDetail ? tickets[0].id : "";
  const [selected, setSelected] = useState(initialId);
  const [detail, setDetail] = useState(initialDetail);
  const [detailFor, setDetailFor] = useState(initialId);
  const latestRequest = useRef(0);
  const [status, setStatus] = useState(initialDetail?.status ?? "open");
  const [note, setNote] = useState("");
  const [reply, setReply] = useState(false);
  const [reopenReason, setReopenReason] = useState("");
  const [busy, setBusy] = useState(false);
  const closed = detail?.status === "closed";
  const resolved = detail?.status === "resolved";
  const canReopen = Boolean((closed || resolved) && detail?.updated_at);
  const visible = useMemo(
    () =>
      filter === "all"
        ? items
        : items.filter((ticket) => ticket.status === filter),
    [filter, items],
  );

  async function loadTickets(state: string, page: number, replace: boolean) {
    const version = replace ? ++listVersion.current : listVersion.current;
    setListLoading(true);
    try {
      const query = new URLSearchParams({ page: String(page) });
      if (state !== "all") query.set("status", state);
      if (reference) query.set("reference", reference);
      const response = await fetch(
        "/api/support/admin/tickets?" + query.toString(),
        {
          cache: "no-store",
        },
      );
      const body = (await response.json()) as {
        tickets?: TicketSummary[];
        next_page?: number | null;
        detail?: string;
      };
      if (!response.ok)
        throw new Error(body.detail || "Could not load tickets.");
      if (version !== listVersion.current) return;
      const batch = ticketsMatchingReference(body.tickets ?? [], reference);
      setItems((previous) =>
        replace
          ? batch
          : [
              ...previous,
              ...batch.filter(
                (ticket) =>
                  !previous.some((existing) => existing.id === ticket.id),
              ),
            ],
      );
      setNextPage(body.next_page ?? null);
    } catch (error) {
      if (version === listVersion.current) {
        toast.error(
          error instanceof Error ? error.message : "Could not load tickets.",
        );
      }
    } finally {
      if (version === listVersion.current) setListLoading(false);
    }
  }

  function selectFilter(value: string) {
    if (value === filter) return;
    setFilter(value);
    setItems([]);
    setNextPage(null);
    setSelected("");
    setDetail(null);
    setDetailFor("");
    latestRequest.current++;
    void loadTickets(value, 1, true);
  }

  async function inspect(ticketId: string) {
    const version = ++latestRequest.current;
    setSelected(ticketId);
    setDetail(null);
    setDetailFor("");
    try {
      const response = await fetch("/api/support/admin/tickets/" + ticketId, {
        cache: "no-store",
      });
      const body = (await response.json()) as TicketDetail & {
        detail?: string;
      };
      if (!response.ok)
        throw new Error(body.detail || "Could not load ticket.");
      if (version !== latestRequest.current) return;
      setDetail(body);
      setDetailFor(ticketId);
      setStatus(body.status);
      setNote("");
      setReply(false);
      setReopenReason("");
    } catch (error) {
      if (version !== latestRequest.current) return;
      setSelected("");
      setDetailFor("");
      toast.error(
        error instanceof Error ? error.message : "Could not load ticket.",
      );
    }
  }

  async function save(event: FormEvent<HTMLFormElement>, reopen = false) {
    event.preventDefault();
    if (!selected || busy || !detail || selected !== detailFor) return;
    const reason = reopenReason.trim();
    if (reopen && (!canReopen || !reason)) return;
    if (!reopen && (closed || (resolved && status !== "resolved" && status !== "closed"))) return;
    const listVersionAtSave = listVersion.current;
    const ticketVersionAtSave = latestRequest.current;
    setBusy(true);
    try {
      const response = await fetch("/api/support/admin/tickets/" + selected, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(reopen
          ? { version: detail.updated_at, reopen_reason: reason }
          : { status, ...(note.trim() ? { note: note.trim(), reply } : {}) }),
      });
      const data = (await response.json()) as { detail?: string; status?: string };
      if (!response.ok)
        throw new Error(data.detail || "Could not save ticket.");
      if (reopen && data.status !== "open")
        throw new Error("Ticket reopening was not confirmed. Reload the ticket.");
      toast.success(reopen ? "Ticket reopened" : "Ticket updated");
      // Do not overwrite a newer filter selection or another ticket with the
      // older save response. The selected filter starts its own list request.
      if (
        listVersionAtSave === listVersion.current &&
        ticketVersionAtSave === latestRequest.current
      ) {
        await inspect(selected);
        if (listVersionAtSave === listVersion.current) {
          await loadTickets(filter, 1, true);
        }
      }
      router.refresh();
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : "Could not save ticket.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="support-inbox">
      <div className="support-inbox-toolbar">
        <form
          className="support-inbox-search"
          action="/dashboard/support"
          method="get"
        >
          <label htmlFor="ticket-reference">Ticket reference</label>
          <div>
            <input
              id="ticket-reference"
              name="reference"
              maxLength={15}
              required
              placeholder="HS-123456789ABC"
              defaultValue={reference ?? ""}
              spellCheck={false}
              autoComplete="off"
            />
            <button type="submit">Find ticket</button>
            {(reference || invalidReference) && (
              <Link href="/dashboard/support">Clear</Link>
            )}
          </div>
          {invalidReference && (
            <p role="alert">Enter the HS- reference from the ticket email.</p>
          )}
        </form>
        <label>
          Filter status{" "}
          <select
            value={filter}
            disabled={invalidReference}
            onChange={(e) => selectFilter(e.target.value)}
          >
            <option value="all">All tickets</option>
            {Object.entries(statusNames).map(([code, label]) => (
              <option key={code} value={code}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <span>
          {visible.length} loaded ticket{visible.length === 1 ? "" : "s"}
        </span>
      </div>
      <div className="support-inbox-main">
        <div
          className="support-inbox-list"
          role="list"
          aria-label="Support tickets"
        >
          {!visible.length && (
            <p>
              {listLoading
                ? "Loading tickets…"
                : reference
                  ? "No tickets match this reference and status."
                  : "No tickets in this view."}
            </p>
          )}
          {visible.map((ticket) => (
            <button
              type="button"
              role="listitem"
              className={
                "support-inbox-item" + (selected === ticket.id ? " active" : "")
              }
              onClick={() => inspect(ticket.id)}
              key={ticket.id}
            >
              <span>
                {ticket.reference} ·{" "}
                {statusNames[ticket.status] ?? ticket.status}
              </span>
              <strong>{ticket.subject}</strong>
              <small>
                {categoryNames[ticket.category] ?? ticket.category} ·{" "}
                {ticket.priority}
              </small>
            </button>
          ))}
          {nextPage !== null && (
            <button
              type="button"
              disabled={listLoading}
              onClick={() => void loadTickets(filter, nextPage, false)}
            >
              {listLoading ? "Loading…" : "Load more tickets"}
            </button>
          )}
        </div>
        <div className="support-inbox-detail">
          {!selected && (
            <p>Select a ticket to inspect its history and respond.</p>
          )}
          {selected && (!detail || selected !== detailFor) && (
            <p>Loading ticket…</p>
          )}
          {detail && selected === detailFor && (
            <>
              <div className="support-inbox-detail-title">
                <span>{detail.reference}</span>
                <h2>{detail.subject}</h2>
                <p>
                  {detail.email} ·{" "}
                  {categoryNames[detail.category] ?? detail.category}
                </p>
              </div>
              <h3>Customer request</h3>
              <p className="support-inbox-body">{detail.description}</p>
              <section>
                <h3>Conversation context</h3>
                {detail.conversation.length === 0 ? (
                  <p>
                    There are no Support chat messages attached to this ticket.
                  </p>
                ) : (
                  detail.conversation.map((message, index) => (
                    <div className="support-inbox-note" key={index}>
                      <strong>
                        {message.role === "assistant"
                          ? "Hookstride Support"
                          : "Customer"}
                      </strong>
                      <p>{message.content}</p>
                    </div>
                  ))
                )}
              </section>
              {detail.notes.length > 0 && (
                <section>
                  <h3>Responses and internal notes</h3>
                  {detail.notes.map((item, index) => (
                    <div className="support-inbox-note" key={index}>
                      <strong>
                        {item.customer ? "Customer message" : item.public ? "Reply to customer" : "Internal note"}
                      </strong>
                      <p>{item.content}</p>
                    </div>
                  ))}
                </section>
              )}
              {closed && <p>Closed tickets are read-only until reopened.</p>}
              {canReopen && (
                <form className="support-inbox-form" onSubmit={(event) => void save(event, true)}>
                  <label>
                    Private reason for reopening
                    <textarea value={reopenReason} maxLength={400} required rows={2}
                      onChange={(event) => setReopenReason(event.target.value)} />
                  </label>
                  <button type="submit" disabled={busy || !reopenReason.trim()}>
                    Reopen ticket
                  </button>
                </form>
              )}
              {!closed && <form className="support-inbox-form" onSubmit={save}>
                <label>
                  Ticket status
                  <select
                    value={status}
                    onChange={(e) => setStatus(e.target.value)}
                  >
                    {Object.entries(statusNames)
                      .filter(([code]) => !resolved || code === "resolved" || code === "closed")
                      .map(([code, label]) => (
                      <option key={code} value={code}>
                        {label}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Message or internal note
                  <textarea
                    value={note}
                    maxLength={4000}
                    rows={4}
                    placeholder="Add a note or reply…"
                    onChange={(e) => setNote(e.target.value)}
                  />
                </label>
                <label className="support-inbox-check">
                  <input
                    type="checkbox"
                    checked={reply}
                    onChange={(e) => setReply(e.target.checked)}
                  />
                  Send this message to the customer
                </label>
                <button
                  type="submit"
                  disabled={busy || (reply && !note.trim())}
                >
                  {busy ? "Saving…" : "Save update"}
                </button>
              </form>}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
