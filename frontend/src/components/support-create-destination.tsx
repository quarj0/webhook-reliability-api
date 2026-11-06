"use client";

import { FormEvent, useState } from "react";
import toast from "react-hot-toast";

export function SupportCreateDestination({
  projectId, onBack,
}: { projectId: string; onBack: () => void }) {
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [review, setReview] = useState<{ name: string; url: string } | null>(null);
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);

  function propose(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!name.trim() || !url.startsWith("https://")) return;
    setReview({ name: name.trim(), url: url.trim() });
  }

  async function confirm() {
    if (!review || busy) return;
    setBusy(true);
    try {
      const response = await fetch(
        "/api/projects/" + projectId + "/destinations", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(review),
        },
      );
      const data = await response.json() as { detail?: string; signing_secret?: string };
      if (!response.ok) throw new Error(data.detail || "Destination was not created.");
      setSecret(data.signing_secret ?? "");
      setReview(null);
      setName("");
      setUrl("");
      toast.success("Destination created.");
    } catch (error) {
      toast.error((error as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="hs-support-workspace">
      <button type="button" className="hs-support-back" onClick={onBack}>← Back to chat</button>
      <h3>Create destination</h3>
      <p>Connect an HTTPS receiver to your selected project. Nothing is created without confirmation.</p>
      {secret && (
        <div className="hs-support-action-note" role="status">
          <strong>Save this destination signing secret now.</strong>
          <code className="hs-support-secret">{secret}</code>
          <p>Keep it private. It is not stored in Support chat history.</p>
          <button type="button" onClick={() => setSecret("")}>I've saved it</button>
        </div>
      )}
      <form className="hs-support-action-form" onSubmit={propose}>
        <label>Destination name<input required maxLength={120} value={name}
          onChange={(e) => setName(e.target.value)} /></label>
        <label>HTTPS receiving URL<input required type="url" maxLength={500}
          pattern="https://.*" placeholder="https://example.com/webhooks/hookstride"
          value={url} onChange={(e) => setUrl(e.target.value)} /></label>
        <button type="submit" disabled={busy}>Review destination</button>
      </form>
      {review && (
        <div className="hs-support-action-review" role="group" aria-label="Confirm destination creation">
          <strong>Confirm new destination</strong>
          <p>{review.name}</p>
          <p>{review.url}</p>
          <div className="hs-support-inline-actions">
            <button type="button" disabled={busy} onClick={() => void confirm()}>
              {busy ? "Creating…" : "Confirm create"}
            </button>
            <button type="button" disabled={busy} onClick={() => setReview(null)}>Cancel</button>
          </div>
        </div>
      )}
    </div>
  );
}
