"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import type { Destination } from "@/lib/types";

export function DestinationGeneralForm({ projectId, initial, canManage }: {
  projectId: string; initial: Destination; canManage: boolean;
}) {
  const router = useRouter();
  const [saved, setSaved] = useState(initial);
  const [name, setName] = useState(initial.name);
  const [url, setUrl] = useState(initial.url);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ error: boolean; text: string }>();
  const changed = name.trim() !== saved.name || url.trim() !== saved.url;

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canManage || busy || !changed) return;
    try {
      const parsed = new URL(url.trim());
      if (parsed.protocol !== "https:" || !name.trim()) throw new Error();
    } catch {
      setFeedback({ error: true, text: "Enter a name and a valid HTTPS destination URL." });
      return;
    }
    setBusy(true);
    setFeedback(undefined);
    try {
      const response = await fetch("/api/projects/" + projectId + "/destinations/" + initial.id, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: name.trim(), url: url.trim() }),
      });
      const data = await response.json().catch(() => null);
      if (!response.ok || data?.id !== initial.id || typeof data.name !== "string" || typeof data.url !== "string") {
        throw new Error(typeof data?.detail === "string" ? data.detail : "Could not update the destination.");
      }
      setSaved(data);
      router.refresh();
      setName(data.name);
      setUrl(data.url);
      setFeedback({ error: false, text: "Destination updated. Changes apply to future deliveries." });
    } catch (error) {
      setFeedback({ error: true, text: error instanceof Error ? error.message : "Could not update the destination." });
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="grid gap-3 sm:grid-cols-2" onSubmit={save}>
      <label className="workspace-field">Destination name
        <input disabled={!canManage || busy} value={name} onChange={event => setName(event.target.value)} required maxLength={120} />
      </label>
      <label className="workspace-field">Destination URL
        <input disabled={!canManage || busy} type="url" value={url} onChange={event => setUrl(event.target.value)} required maxLength={500} />
      </label>
      <div>
        <button className="workspace-button" type="submit" disabled={!canManage || busy || !changed}>{busy ? "Saving…" : "Save changes"}</button>
      </div>
      {!canManage && <p className="workspace-muted">You don’t have permission to change this destination.</p>}
      {feedback && <p className="sm:col-span-2" role={feedback.error ? "alert" : "status"}>{feedback.text}</p>}
    </form>
  );
}
