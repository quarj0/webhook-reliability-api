"use client";
import {
  useState,
  type Dispatch,
  type SetStateAction,
  type FormEvent,
} from "react";
type Ticket = {
  id: string;
  subject: string;
  message: string;
  projectId: string;
  createdAt: string;
  status: "Open" | "Closed";
};
const field =
  "w-full rounded-lg bg-[#09090b] border border-zinc-800 px-3 py-2 text-xs text-zinc-100";
export function SupportTickets({
  tickets,
  setTickets,
  projectId,
  environment,
}: {
  tickets: Ticket[];
  setTickets: Dispatch<SetStateAction<Ticket[]>>;
  projectId: string;
  environment: string;
}) {
  const [open, setOpen] = useState(false);
  const [subject, setSubject] = useState("");
  const [message, setMessage] = useState("");
  function create(e: FormEvent) {
    e.preventDefault();
    if (!subject.trim() || !message.trim()) return;
    setTickets((prev) => [
      {
        id: crypto.randomUUID(),
        subject: subject.trim(),
        message: message.trim(),
        projectId,
        createdAt: new Date().toISOString(),
        status: "Open",
      },
      ...prev,
    ]);
    setOpen(false);
    setSubject("");
    setMessage("");
  }
  return (
    <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4 min-w-0">
      <h3 className="text-sm font-semibold text-zinc-100">Support Tickets</h3>
      <p className="text-xs text-zinc-400">
        Create and track support requests in {environment}. Requests are stored
        locally until support is connected.
      </p>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="w-full py-2 rounded-lg bg-indigo-500 text-xs font-medium text-white"
      >
        Create Support Ticket
      </button>
      <div className="space-y-3">
        {tickets.length === 0 ? (
          <p className="text-xs text-zinc-500">No support tickets.</p>
        ) : (
          tickets.map((ticket) => (
            <div
              key={ticket.id}
              className="rounded-lg border border-zinc-800 p-3 space-y-2 text-xs"
            >
              <div className="flex flex-wrap justify-between gap-2">
                <span className="font-medium text-zinc-100 wrap-break-word">
                  {ticket.subject}
                </span>
                <span className="text-indigo-300">{ticket.status}</span>
              </div>
              <p className="text-zinc-400 whitespace-pre-wrap wrap-break-word">
                {ticket.message}
              </p>
              <p className="text-zinc-500">
                HS-{ticket.id.slice(0, 8).toUpperCase()}
              </p>
              <button
                type="button"
                className="text-indigo-300"
                onClick={() =>
                  setTickets((prev) =>
                    prev.map((t) =>
                      t.id === ticket.id
                        ? {
                            ...t,
                            status: t.status === "Open" ? "Closed" : "Open",
                          }
                        : t,
                    ),
                  )
                }
              >
                {ticket.status === "Open" ? "Close ticket" : "Reopen ticket"}
              </button>
            </div>
          ))
        )}
      </div>
      {open && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <form
            role="dialog"
            aria-modal="true"
            aria-label="Create Support Ticket"
            onSubmit={create}
            className="w-full max-w-md rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"
          >
            <h3 className="text-sm font-semibold text-zinc-100">
              Create Support Ticket
            </h3>
            <label className="block space-y-1 text-xs text-zinc-400">
              <span>Subject</span>
              <input
                required
                maxLength={120}
                className={field}
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
              />
            </label>
            <label className="block space-y-1 text-xs text-zinc-400">
              <span>Message</span>
              <textarea
                required
                rows={5}
                maxLength={4000}
                className={field}
                value={message}
                onChange={(e) => setMessage(e.target.value)}
              />
            </label>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                className="px-3 py-2 rounded-lg border border-zinc-700 text-xs"
                onClick={() => setOpen(false)}
              >
                Cancel
              </button>
              <button
                type="submit"
                className="px-3 py-2 rounded-lg bg-indigo-500 text-xs text-white"
              >
                Save Ticket
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
