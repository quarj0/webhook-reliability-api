"use client";

import toast from "react-hot-toast";

import { Fragment, FormEvent, useState } from "react";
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
  const [editName, setEditName] = useState("");
  const [editUrl, setEditUrl] = useState("");

  const [busy, setBusy] = useState(false);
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

  function startEdit(item: Destination) {
    setSecret("");
    setEditingId(item.id);
    setEditName(item.name);
    setEditUrl(item.url);
  }

  async function saveEdit(event: FormEvent<HTMLFormElement>, item: Destination) {
    event.preventDefault();
    const newName = editName.trim();
    const newUrl = editUrl.trim();
    if (!newName || !newUrl.startsWith("https://")) {
      toast.error("Enter a name and a valid HTTPS destination URL.");
      return;
    }
    if (newName === item.name && newUrl === item.url) {
      setEditingId(null);
      return;
    }
    setBusy(true);
    setSecret("");
    try {
      const response = await fetch(base + "/" + item.id, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: newName, url: newUrl }),
      });
      const data = (await response.json()) as Destination & Feedback;
      if (!response.ok || !data.id) {
        toast.error(errorMessage(data, "Could not update destination."));
        return;
      }
      setItems((previous) =>
        previous.map((current) => (current.id === item.id ? data : current)),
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
    if (
      !window.confirm(
        `Delete "${item.name}"? This cannot be undone. Destinations with delivery history or routing references cannot be deleted; pause them instead.`,
      )
    )
      return;
    setBusy(true);
    setSecret("");
    try {
      const response = await fetch(base + "/" + item.id, {
        method: "DELETE",
      });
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
                  <Fragment key={item.id}>
                  <tr className="destination-row">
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
                              aria-expanded={editingId === item.id}
                              onClick={() =>
                                editingId === item.id ? setEditingId(null) : startEdit(item)
                              }
                            >
                              {editingId === item.id ? "Cancel edit" : "Edit"}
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
                  {canManage && editingId === item.id && (
                    <tr className="destination-edit-row">
                      <td colSpan={4}>
                        <form
                          className="workspace-form-grid destination-edit-form"
                          onSubmit={(event) => void saveEdit(event, item)}
                          aria-label={`Edit ${item.name}`}
                        >
                          <label className="workspace-field">
                            <span>Destination name</span>
                            <input
                              required
                              maxLength={120}
                              value={editName}
                              disabled={busy}
                              onChange={(event) => setEditName(event.target.value)}
                            />
                          </label>
                          <label className="workspace-field">
                            <span>HTTPS webhook URL</span>
                            <input
                              required
                              type="url"
                              maxLength={500}
                              value={editUrl}
                              disabled={busy}
                              onChange={(event) => setEditUrl(event.target.value)}
                            />
                          </label>
                          <div className="workspace-actions workspace-full">
                            <button className="workspace-button" disabled={busy} type="submit">
                              {busy ? "Saving…" : "Save changes"}
                            </button>
                            <button
                              className="workspace-button workspace-button-alt"
                              disabled={busy}
                              type="button"
                              onClick={() => setEditingId(null)}
                            >
                              Cancel
                            </button>
                          </div>
                          <p className="workspace-muted workspace-full destination-edit-help">
                            Changes apply to future deliveries. Existing attempts stay in history.
                          </p>
                        </form>
                      </td>
                    </tr>
                  )}
                  </Fragment>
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
