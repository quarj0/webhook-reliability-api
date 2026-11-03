"use client";

import { FormEvent, useState } from "react";
import type { ApiKey } from "@/lib/types";

export function KeyManager({
  projectId,
  initialKeys,
  canManage = true,
}: {
  projectId: string;
  initialKeys: ApiKey[];
  canManage?: boolean;
}) {
  const [keys, setKeys] = useState(initialKeys);
  const [name, setName] = useState("");
  const [days, setDays] = useState("90");
  const [secret, setSecret] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setSecret("");
    try {
      const response = await fetch("/api/projects/" + projectId + "/keys", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, expires_days: Number(days) }),
      });
      const data = (await response.json()) as {
        detail?: string;
        api_key?: ApiKey;
        key?: string;
      };
      if (!response.ok || !data.api_key || !data.key) {
        setError(data.detail || "Could not issue API key.");
        return;
      }
      setKeys((old) => [data.api_key!, ...old]);
      setSecret(data.key);
      setName("");
    } catch {
      setError("The API key service is unavailable.");
    } finally {
      setBusy(false);
    }
  }
  async function revoke(keyId: string) {
    if (
      !window.confirm(
        "Revoke this API key? This immediately disables its access.",
      )
    )
      return;
    setBusy(true);
    setError("");
    try {
      const response = await fetch(
        "/api/projects/" + projectId + "/keys/" + keyId,
        { method: "DELETE" },
      );
      if (!response.ok) {
        setError("Could not revoke API key.");
        return;
      }
      setKeys((old) =>
        old.map((key) =>
          key.id === keyId ? { ...key, is_active: false } : key,
        ),
      );
    } catch {
      setError("Could not connect to the API key service.");
    } finally {
      setBusy(false);
    }
  }

  async function rotate(keyId: string) {
    if (
      !window.confirm(
        "Rotate this key? The old key will immediately stop working.",
      )
    )
      return;
    setBusy(true);
    setError("");
    setNotice("");
    setSecret("");
    try {
      const response = await fetch(
        "/api/projects/" + projectId + "/keys/" + keyId + "/rotate",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ expires_days: Number(days) }),
        },
      );
      const data = (await response.json()) as {
        detail?: string;
        api_key?: ApiKey;
        key?: string;
      };
      if (!response.ok || !data.api_key || !data.key) {
        setError(data.detail || "Could not rotate API key.");
        return;
      }
      setKeys((old) => [
        data.api_key!,
        ...old.map((item) =>
          item.id === keyId ? { ...item, is_active: false } : item,
        ),
      ]);
      setSecret(data.key);
      setNotice(
        "Replacement key issued. Update your application's environment.",
      );
    } catch {
      setError("The API key service is unavailable.");
    } finally {
      setBusy(false);
    }
  }

  async function remove(keyId: string) {
    if (
      !window.confirm(
        "Permanently delete this API key record? This cannot be undone.",
      )
    )
      return;
    setBusy(true);
    setError("");
    setNotice("");
    setSecret("");
    try {
      const response = await fetch(
        "/api/projects/" + projectId + "/keys/" + keyId + "/delete",
        { method: "POST" },
      );
      if (!response.ok) {
        setError("Could not delete API key.");
        return;
      }
      setKeys((old) => old.filter((item) => item.id !== keyId));
      setNotice("API key permanently deleted. The action was audited.");
    } catch {
      setError("The API key service is unavailable.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="content-card hs-project-keys" id="keys">
      <div className="card-head">
        <div>
          <span className="kicker">CREDENTIALS</span>
          <h2>API keys</h2>
        </div>
        <span className="count">
          {keys.filter((k) => k.is_active).length} active
        </span>
      </div>
      {secret && (
        <div className="secret-panel" role="status" aria-label="New API key">
          <div>
            <strong>Save your new key now.</strong>
            <p>
              It is shown only once. Put it in your backend secrets manager.
            </p>
          </div>
          <div className="secret-row">
            <code id="issued-project-api-key">{secret}</code>
            <button
              type="button"
              className="copy-btn"
              data-copy="issued-project-api-key"
            >
              Copy key
            </button>
          </div>
        </div>
      )}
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
      {canManage && (
        <form onSubmit={create} className="card-form">
          <label>
            <span>Key name</span>
            <input
              required
              maxLength={120}
              autoComplete="off"
              placeholder="Production API key"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label>
            <span>Expires after</span>
            <select
              aria-label="Key lifetime"
              required
              value={days}
              onChange={(e) => setDays(e.target.value)}
            >
              <option value="7">7 days</option>
              <option value="30">30 days</option>
              <option value="90">90 days (recommended)</option>
              <option value="180">180 days</option>
              <option value="365">1 year</option>
              <option value="730">2 years</option>
              <option value="1095">3 years</option>
              <option value="3650">Up to 10 years (higher risk)</option>
            </select>
          </label>
          <p className="key-policy-note">
            Choose a lifetime per key. Active keys can be rotated or deleted at
            any time.
          </p>
          <button className="action-button" type="submit" disabled={busy}>
            {busy ? "Generating…" : "Generate API key →"}
          </button>
        </form>
      )}
      <div className="item-list">
        {keys.map((key) => (
          <div className="list-item key-management-item" key={key.id}>
            <span className="item-icon key-icon">⌘</span>
            <div className="item-main">
              <strong>{key.name}</strong>
              <span className="mono">{key.masked_key}</span>
              <small>
                {key.expires_at
                  ? "Expires " +
                    new Date(key.expires_at).toLocaleDateString("en-GB", {
                      day: "numeric",
                      month: "short",
                      year: "numeric",
                    })
                  : "No expiration"}
                {" · "}
                {key.is_active ? "Active" : "Revoked"}
              </small>
            </div>
            {canManage && (
              <div className="key-row-actions">
                {key.is_active && (
                  <>
                    <button
                      type="button"
                      className="workspace-button workspace-button-alt"
                      disabled={busy}
                      onClick={() => void rotate(key.id)}
                    >
                      Rotate
                    </button>
                    <button
                      type="button"
                      className="workspace-button workspace-button-alt"
                      disabled={busy}
                      onClick={() => void revoke(key.id)}
                    >
                      Revoke
                    </button>
                  </>
                )}
                <button
                  type="button"
                  className="workspace-button workspace-button-danger"
                  disabled={busy}
                  onClick={() => void remove(key.id)}
                >
                  Delete
                </button>
              </div>
            )}
          </div>
        ))}
        {keys.length === 0 && (
          <div className="empty-state">
            Generate an API key to authorize your application's requests.
          </div>
        )}
      </div>
    </section>
  );
}
