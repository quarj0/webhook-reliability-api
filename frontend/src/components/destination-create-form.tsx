"use client";

import { useEffect, useId, useState, type FormEvent } from "react";
import toast from "react-hot-toast";

import type { Destination } from "@/lib/types";

type SecretResponse = {
  destination?: Destination;
  signing_secret?: string;
  detail?: string;
};
type Feedback = { detail?: string; [key: string]: unknown };
function errorMessage(body: Feedback, fallback: string) {
  const detail = body.detail;
  if (typeof detail === "string") return detail;
  const first = Object.values(body)
    .flat()
    .find((value) => typeof value === "string");
  return typeof first === "string" ? first : fallback;
}

export function DestinationCreateForm({ projectId, onCreated, onCancel }: {
  projectId: string;
  onCreated: (destination: Destination, signingSecret: string) => void;
  onCancel?: () => void;
}) {
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [hydrated, setHydrated] = useState(false);
  const titleId = useId();
  const base = "/api/projects/" + projectId + "/destinations";
  // The submit button activates only after its client handler is mounted.
  // eslint-disable-next-line react-hooks/set-state-in-effect
  useEffect(() => setHydrated(true), []);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    try {
      const response = await fetch(base, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, url }),
      });
      const data = (await response.json()) as SecretResponse;
      if (!response.ok || !data.destination) {
        toast.error(errorMessage(data, "Could not create destination."));
        return;
      }
      onCreated(data.destination, data.signing_secret ?? "");
      setName("");
      setUrl("");
    } catch {
      toast.error("Could not connect to the destination service.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      className="workspace-card"
      aria-labelledby={titleId}
    >
      <div className="workspace-card-head">
        <div>
          <h2 id={titleId}>Add a destination</h2>
          <p>Use an HTTPS endpoint that accepts signed POST requests.</p>
        </div>
        {onCancel && <button type="button" className="workspace-button workspace-button-alt" onClick={onCancel} disabled={busy}>Cancel</button>}
      </div>
      <form className="workspace-form-grid" onSubmit={create}>
        <label className="workspace-field">
          <span>Destination name</span>
          <input
            maxLength={120}
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Task update receiver"
          />
        </label>
        <label className="workspace-field">
          <span>HTTPS webhook URL</span>
          <input
            type="url"
            required
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://api.example.com/webhooks/hookstride/"
          />
        </label>
        <div className="workspace-actions workspace-full">
          <button
            className="workspace-button"
            type="submit"
            disabled={busy || !hydrated}
          >
            {busy ? "Saving…" : "Add destination →"}
          </button>
        </div>
      </form>
    </section>
  );
}
