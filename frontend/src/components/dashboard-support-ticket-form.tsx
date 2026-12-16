"use client";

import { useState, type FormEvent } from "react";

const field = "min-w-0 rounded-lg border border-zinc-300 bg-zinc-50 px-3 py-2 text-sm [html[data-theme=dark]_&]:border-zinc-800 [html[data-theme=dark]_&]:bg-[#09090b]";
const primary = "rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50";

export function DashboardSupportTicketForm({ onSubmit, onCancel, busy = false, unavailable = false, error, submitLabel = "Send ticket" }: {
  onSubmit: (draft: { subject: string; description: string }) => void | Promise<void>;
  onCancel: () => void;
  busy?: boolean;
  unavailable?: boolean;
  error?: string;
  submitLabel?: string;
}) {
  const [invalid, setInvalid] = useState(false);
  const message = invalid ? "Enter at least 5 characters for the subject and 15 for the description." : error;
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || unavailable) return;
    const data = new FormData(event.currentTarget);
    const subject = String(data.get("subject") ?? "").trim();
    const description = String(data.get("description") ?? "").trim();
    const valid = subject.length >= 5 && description.length >= 15;
    setInvalid(!valid);
    if (valid) void onSubmit({ subject, description });
  }
  return <form onSubmit={submit} className="space-y-3">
          <label className="block space-y-1 text-xs">Subject<input autoFocus className={field + " block w-full"} name="subject" required minLength={5} maxLength={160} disabled={busy} /></label>
          <label className="block space-y-1 text-xs">What happened?<textarea className={field + " block w-full"} name="description" required minLength={15} maxLength={4000} rows={4} disabled={busy} /></label>
          {message && <p role="alert" className="text-xs text-red-700 [html[data-theme=dark]_&]:text-red-300">{message}</p>}
          <div className="flex flex-wrap gap-3">
            <button type="submit" disabled={busy || unavailable} className={primary}>{busy ? "Sending…" : submitLabel}</button>
            <button type="button" disabled={busy} className="text-xs underline" onClick={() => { onCancel(); }}>Cancel</button>
          </div>
        </form>;
}
