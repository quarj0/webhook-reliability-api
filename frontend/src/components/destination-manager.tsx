"use client";

import toast from "react-hot-toast";

import { FormEvent, useEffect, useState } from "react";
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
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingName, setEditingName] = useState("");
  const [editingUrl, setEditingUrl] = useState("");

  const [busy, setBusy] = useState(false);
  const [hydrated, setHydrated] = useState(false);
  useEffect(() => setHydrated(true), []);
  const base = "/api/projects/" + projectId + "/destinations";

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setSecret("");
    
    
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
      setItems((previous) => [data.destination!, ...previous]);
      setSecret(data.signing_secret ?? "");
      setName("");
      setUrl("");
    } catch {
      toast.error("Could not connect to the destination service.");
    } finally {
      setBusy(false);
    }
  }

  function beginEdit(item: Destination) {
    setEditingId(item.id);
    setEditingName(item.name);
    setEditingUrl(item.url);
  }

  async function saveEdit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editingId || busy) return;
    setBusy(true);
    try {
      const response = await fetch(base + "/" + editingId, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: editingName.trim(), url: editingUrl.trim() }),
      });
      const data = (await response.json()) as Destination & Feedback;
      if (!response.ok || !data.id) {
        toast.error(errorMessage(data, "Could not update destination."));
        return;
      }
      setItems((previous) =>
        previous.map((current) => (current.id === editingId ? data : current)),
      );
      setEditingId(null);
      toast.success("Destination updated.");
    } catch {
      toast.error("Could not connect to the destination service.");
    } finally {
      setBusy(false);
    }
  }

  async function remove(item: Destination) {
    if (busy || !window.confirm(
      'Delete "' + item.name + '"? This cannot be undone. Destinations with delivery history or routing references cannot be deleted; pause those instead.',
    )) return;
    setBusy(true);
    try {
      const response = await fetch(base + "/" + item.id, { method: "DELETE" });
      if (response.status !== 204) {
        const data = (await response.json()) as Feedback;
        toast.error(errorMessage(data, "Could not delete destination."));
        return;
      }
      setItems((previous) => previous.filter((current) => current.id !== item.id));
      if (editingId === item.id) setEditingId(null);
      toast.success("Destination deleted.");
    } catch {
      toast.error("Could not connect to the destination service.");
    } finally {
      setBusy(false);
    }
  }

  async function toggle(item: Destination) {
    setBusy(true);
    
    
    setSecret("");
    try {
      const response = await fetch(base + "/" + item.id, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ is_active: !item.is_active }),
      });
      const data = (await response.json()) as Destination & Feedback;
      if (!response.ok || !data.id) {
        toast.error(errorMessage(data, "Could not update destination."));
        return;
      }
      setItems((items) =>
        items.map((current) => (current.id === item.id ? data : current)),
      );
      toast.success(
        item.is_active ? "Destination paused." : "Destination activated.",
      );
    } catch {
      toast.error("Could not connect to the destination service.");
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
    
    
    setSecret("");
    try {
      const response = await fetch(base + "/" + item.id + "/rotate-secret", {
        method: "POST",
      });
      const data = (await response.json()) as SecretResponse;
      if (!response.ok || !data.signing_secret) {
        toast.error(errorMessage(data, "Could not rotate secret."));
        return;
      }
      setSecret(data.signing_secret);
      toast.success("Secret rotated. Update your receiver's verification secret.");
    } catch {
      toast.error("Could not connect to the destination service.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="workspace-panels">
      
      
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
          <form className="workspace-form-grid" onSubmit={create} data-ready={hydrated ? "true" : "false"}>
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
        {canManage && editingId && (
          <form
            className="destination-edit-form"
            onSubmit={(event) => void saveEdit(event)}
            aria-label="Edit destination"
          >
            <h3>Edit destination</h3>
            <div className="workspace-form-grid">
              <label className="workspace-field">
                <span>Destination name</span>
                <input
                  autoFocus
                  required
                  maxLength={120}
                  value={editingName}
                  onChange={(event) => setEditingName(event.target.value)}
                />
              </label>
              <label className="workspace-field">
                <span>HTTPS webhook URL</span>
                <input
                  type="url"
                  required
                  maxLength={500}
                  pattern="https://.*"
                  value={editingUrl}
                  onChange={(event) => setEditingUrl(event.target.value)}
                />
              </label>
            </div>
            <p className="workspace-muted">
              The signing secret stays unchanged. New deliveries will use the updated URL.
            </p>
            <div className="workspace-actions">
              <button className="workspace-button" type="submit" disabled={busy}>
                {busy ? "Saving…" : "Save changes"}
              </button>
              <button
                className="workspace-button workspace-button-alt"
                type="button"
                disabled={busy}
                onClick={() => setEditingId(null)}
              >
                Cancel
              </button>
            </div>
          </form>
        )}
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
                              onClick={() => beginEdit(item)}
                            >
                              Edit
                            </button>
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
                            <button
                              type="button"
                              className="destination-action destination-action-danger"
                              disabled={busy}
                              onClick={() => void remove(item)}
                            >
                              Delete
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
