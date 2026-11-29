"use client";

import toast from "react-hot-toast";
import { boundedBackendRead } from "@/lib/bounded-backend-read";

import { FormEvent, useRef, useState } from "react";
import type { ApiKey } from "@/lib/types";
import { OneTimeSecretModal } from "@/components/one-time-secret-modal";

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

  const [busy, setBusy] = useState(false);
  const [unknown, setUnknown] = useState(false);
  const pending = useRef(false);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canManage || pending.current || secret || unknown) return;
    pending.current = true;
    setBusy(true);

    setSecret("");
    try {
      const response = await boundedBackendRead(signal => fetch("/api/projects/" + projectId + "/keys", {
        signal,
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, expires_days: Number(days) }),
      }), r => r.json(), 10000);
      const data = response?.data as {
        detail?: string;
        api_key?: ApiKey;
        key?: string;
      };
      if (!response?.ok || !data?.api_key || typeof data.key !== "string" || !data.key) {
        if (response && [400, 401, 403, 404, 429].includes(response.status)) { toast.error("Could not issue API key."); return; }
        throw new Error("unconfirmed");
      }
      setKeys((old) => [data.api_key!, ...old]);
      setSecret(data.key);
      setName("");
    } catch {
      setUnknown(true);
      toast.error("Key operation could not be confirmed. Reload key history before retrying.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }
  async function revoke(keyId: string) {
    if (!canManage || pending.current || secret || unknown) return;
    if (
      !window.confirm(
        "Revoke this API key? This immediately disables its access.",
      )
    )
      return;
    pending.current = true;
    setBusy(true);

    try {
      const response = await boundedBackendRead(signal => fetch(
        "/api/projects/" + projectId + "/keys/" + keyId,
        { method: "DELETE", signal },
      ), async () => true, 10000);
      if (!response || response.status >= 500) throw new Error("unconfirmed");
      if (!response.ok) {
        toast.error("Could not revoke API key.");
        return;
      }
      setKeys((old) =>
        old.map((key) =>
          key.id === keyId ? { ...key, is_active: false } : key,
        ),
      );
    } catch {
      setUnknown(true);
      toast.error("Key operation could not be confirmed. Reload key history before retrying.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  async function rotate(keyId: string) {
    if (!canManage || pending.current || secret || unknown) return;
    if (
      !window.confirm(
        "Rotate this key? The old key will immediately stop working.",
      )
    )
      return;
    pending.current = true;
    setBusy(true);

    setSecret("");
    try {
      const response = await boundedBackendRead(signal => fetch(
        "/api/projects/" + projectId + "/keys/" + keyId + "/rotate",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ expires_days: Number(days) }),
          signal,
        },
      ), r => r.json(), 10000);
      const data = response?.data as {
        detail?: string;
        api_key?: ApiKey;
        key?: string;
      };
      if (!response?.ok || !data?.api_key || typeof data.key !== "string" || !data.key) {
        if (response && [400, 401, 403, 404, 429].includes(response.status)) { toast.error("Could not rotate API key."); return; }
        throw new Error("unconfirmed");
      }
      setKeys((old) => [
        data.api_key!,
        ...old.map((item) =>
          item.id === keyId ? { ...item, is_active: false } : item,
        ),
      ]);
      setSecret(data.key);
      toast.success(
        "Replacement key issued. Update your application's environment.",
      );
    } catch {
      setUnknown(true);
      toast.error("Key operation could not be confirmed. Reload key history before retrying.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  async function remove(keyId: string) {
    if (!canManage || pending.current || secret || unknown) return;
    if (
      !window.confirm(
        "Permanently delete this API key record? This cannot be undone.",
      )
    )
      return;
    pending.current = true;
    setBusy(true);

    setSecret("");
    try {
      const response = await boundedBackendRead(signal => fetch(
        "/api/projects/" + projectId + "/keys/" + keyId + "/delete",
        { method: "POST", signal },
      ), async () => true, 10000);
      if (!response || response.status >= 500) throw new Error("unconfirmed");
      if (!response.ok) {
        toast.error("Could not delete API key.");
        return;
      }
      setKeys((old) => old.filter((item) => item.id !== keyId));
      toast.success("API key permanently deleted. The action was audited.");
    } catch {
      setUnknown(true);
      toast.error("Key operation could not be confirmed. Reload key history before retrying.");
    } finally {
      pending.current = false;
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
      {unknown && <p role="alert" className="workspace-muted">Key operation unconfirmed. Check the key history before retrying. <button type="button" className="workspace-back" onClick={() => window.location.reload()}>Reload keys</button></p>}
      {secret && (
        <OneTimeSecretModal
          secret={secret}
          title="Save your API key"
          description="This key is shown only once. Store it in your backend secrets manager."
          copyLabel="Copy key"
          onDone={() => setSecret("")}
        />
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
          <button className="action-button" type="submit" disabled={busy || unknown || Boolean(secret)}>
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
                      disabled={busy || unknown || Boolean(secret)}
                      onClick={() => void rotate(key.id)}
                    >
                      Rotate
                    </button>
                    <button
                      type="button"
                      className="workspace-button workspace-button-alt"
                      disabled={busy || unknown || Boolean(secret)}
                      onClick={() => void revoke(key.id)}
                    >
                      Revoke
                    </button>
                  </>
                )}
                <button
                  type="button"
                  className="workspace-button workspace-button-danger"
                  disabled={busy || unknown || Boolean(secret)}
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
