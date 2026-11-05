"use client";

import { FormEvent, useState } from "react";
import Link from "next/link";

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

export function DestinationManager({
  projectId,
  initial,
  canManage,
}: {
  projectId: string;
  initial: Destination[];
  canManage: boolean;
}) {
  const [items, setItems] = useState(initial);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [secret, setSecret] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const base = "/api/projects/" + projectId + "/destinations";

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setSecret("");
    setError("");
    setNotice("");
    try {
      const response = await fetch(base, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, url }),
      });
      const data = (await response.json()) as SecretResponse;
      if (!response.ok || !data.destination) {
        setError(errorMessage(data, "Could not create destination."));
        return;
      }
      setItems((previous) => [data.destination!, ...previous]);
      setSecret(data.signing_secret ?? "");
      setName("");
      setUrl("");
    } catch {
      setError("Could not connect to the destination service.");
    } finally {
      setBusy(false);
    }
  }

  async function toggle(item: Destination) {
    setBusy(true);
    setError("");
    setNotice("");
    setSecret("");
    try {
      const response = await fetch(base + "/" + item.id, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ is_active: !item.is_active }),
      });
      const data = (await response.json()) as Destination & Feedback;
      if (!response.ok || !data.id) {
        setError(errorMessage(data, "Could not update destination."));
        return;
      }
      setItems((items) =>
        items.map((current) => (current.id === item.id ? data : current)),
      );
      setNotice(
        item.is_active ? "Destination paused." : "Destination activated.",
      );
    } catch {
      setError("Could not connect to the destination service.");
    } finally {
      setBusy(false);
    }
  }

  async function rotate(item: Destination) {
    if (
      !window.confirm(
        "Rotate the signing secret? The old secret will stop verifying deliveries.",
      )
    )
      return;
    setBusy(true);
    setError("");
    setNotice("");
    setSecret("");
    try {
      const response = await fetch(base + "/" + item.id + "/rotate-secret", {
        method: "POST",
      });
      const data = (await response.json()) as SecretResponse;
      if (!response.ok || !data.signing_secret) {
        setError(errorMessage(data, "Could not rotate secret."));
        return;
      }
      setSecret(data.signing_secret);
      setNotice("Secret rotated. Update your receiver's verification secret.");
    } catch {
      setError("Could not connect to the destination service.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="workspace-panels">
      {error && (
        <p role="alert" className="inline-error">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="toast">
          {notice}
        </p>
      )}
      {secret && (
        <section
          className="workspace-card"
          role="status"
          aria-label="One-time destination signing secret"
        >
          <h2>Save your signing secret now</h2>
          <p>
            The secret is shown only once. Store it in the receiving backend;
            never in your frontend.
          </p>
          <div className="workspace-actions">
            <code className="workspace-secret">{secret}</code>
            <button
              type="button"
              className="workspace-button workspace-button-alt"
              onClick={() => void navigator.clipboard.writeText(secret)}
            >
              Copy secret
            </button>
          </div>
        </section>
      )}
      {canManage && (
        <section
          className="workspace-card"
          aria-labelledby="destination-create-heading"
        >
          <div className="workspace-card-head">
            <div>
              <h2 id="destination-create-heading">Add a destination</h2>
              <p>Use an HTTPS endpoint that accepts signed POST requests.</p>
            </div>
            <span className="workspace-badge">HTTPS</span>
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
                disabled={busy}
              >
                {busy ? "Saving…" : "Add destination →"}
              </button>
            </div>
          </form>
        </section>
      )}
      <section
        className="workspace-card destination-list-section"
        aria-labelledby="destinations-heading"
      >
        <div className="workspace-card-head">
          <div>
            <h2 id="destinations-heading">Your destinations</h2>
            <Link className="step-link" href="/docs#webhook-security">
              Signature verification ↗
            </Link>
          </div>
          <span className="workspace-badge">{items.length} {items.length === 1 ? "destination" : "destinations"}</span>
        </div>
        {items.length ? (
          <div className="workspace-scroll destination-list-scroll">
            <table className="workspace-table destination-table">
              <thead>
                <tr>
                  <th>Destination</th>
                  <th>Receiving URL</th>
                  <th>Status</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr className="destination-row" key={item.id}>
                    <td data-label="Destination">
                      <strong>{item.name}</strong>
                      <br />
                      <code className="workspace-muted">{item.id}</code>
                    </td>
                    <td className="workspace-url" data-label="Receiving URL">{item.url}</td>
                    <td data-label="Status">
                      <span className="workspace-badge destination-status-badge">
                        {item.is_active ? "Active" : "Paused"}
                      </span>
                    </td>
                    <td data-label="Actions">
                      <div className="workspace-actions workspace-row-actions destination-actions">
                        <Link
                          className="destination-action"
                          href={
                            "/dashboard/projects/" +
                            projectId +
                            "/destinations/" +
                            item.id +
                            "/delivery"
                          }
                        >
                          Delivery settings ↗
                        </Link>
                        {canManage && (
                          <>
                            <button
                              type="button"
                              className="destination-action"
                              disabled={busy}
                              onClick={() => void toggle(item)}
                            >
                              {item.is_active ? "Pause" : "Resume"}
                            </button>
                            <button
                              type="button"
                              className="destination-action destination-action-danger"
                              disabled={busy}
                              onClick={() => void rotate(item)}
                            >
                              Rotate secret
                            </button>
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="workspace-empty">
            No destinations yet. Add your first receiving URL to start
            delivering events.
          </div>
        )}
      </section>
    </div>
  );
}
