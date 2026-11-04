"use client";

import { FormEvent, useState } from "react";

type Contract = {
  payload_format: string;
  field_map: Record<string, unknown>;
  auth_mode: string;
  credential_configured: boolean;
};

export function DeliveryContractForm({
  initial,
  projectId,
  destinationId,
}: {
  initial: Contract;
  projectId: string;
  destinationId: string;
}) {
  const [format, setFormat] = useState(initial.payload_format);
  const [mapping, setMapping] = useState(
    JSON.stringify(initial.field_map, null, 2),
  );
  const [mode, setMode] = useState(initial.auth_mode);
  const [credential, setCredential] = useState("");
  const [configured, setConfigured] = useState(initial.credential_configured);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setNotice("");
    setBusy(true);
    let field_map: unknown = {};
    try {
      field_map = JSON.parse(mapping);
      if (
        !field_map ||
        typeof field_map !== "object" ||
        Array.isArray(field_map)
      ) {
        throw new Error("Field mapping must be a JSON object.");
      }
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
      return;
    }
    try {
      const response = await fetch(
        "/api/control/projects/" +
          projectId +
          "/destinations/" +
          destinationId +
          "/delivery",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            payload_format: format,
            field_map,
            auth_mode: mode,
            ...(credential ? { credential } : {}),
          }),
        },
      );
      const payload = (await response.json()) as {
        credential_configured?: boolean;
        detail?: string;
      };
      if (!response.ok)
        throw new Error(payload.detail || "Invalid delivery configuration.");
      setConfigured(Boolean(payload.credential_configured));
      setCredential("");
      setNotice("Destination delivery contract saved.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section
      className="workspace-card"
      aria-labelledby="delivery-contract-heading"
    >
      <div className="workspace-card-head">
        <div>
          <h2 id="delivery-contract-heading">
            Delivery format &amp; authentication
          </h2>
          <p>
            Manage the JSON representation and receiver credentials for this
            destination.
          </p>
        </div>
        <span className="workspace-badge">Signed delivery</span>
      </div>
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
      <form onSubmit={save}>
        <div className="workspace-form-grid">
          <label className="workspace-field">
            <span>Payload format</span>
            <select value={format} onChange={(e) => setFormat(e.target.value)}>
              <option value="envelope">Standard signed envelope</option>
              <option value="raw">Original JSON payload</option>
              <option value="mapped">Mapped JSON payload</option>
            </select>
          </label>
          <label className="workspace-field">
            <span>Destination authorization</span>
            <select value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="signed">Hookstride HMAC signed request</option>
              <option value="bearer">Bearer token + HMAC signed request</option>
              <option value="api_key">X-Api-Key + HMAC signed request</option>
            </select>
          </label>
          {format === "mapped" && (
            <label className="workspace-field workspace-full">
              <span>Field map (JSON)</span>
              <textarea
                className="workspace-contract-json"
                value={mapping}
                rows={9}
                spellCheck={false}
                onChange={(e) => setMapping(e.target.value)}
              />
            </label>
          )}
          {mode !== "signed" && (
            <label className="workspace-field workspace-full">
              <span>Receiver credential</span>
              <input
                value={credential}
                type="password"
                autoComplete="off"
                placeholder={
                  configured
                    ? "Already configured — leave blank to keep"
                    : "Paste receiver's token"
                }
                onChange={(e) => setCredential(e.target.value)}
              />
              <span className="workspace-muted">
                The credential is encrypted at rest and never returned after
                saving.
              </span>
            </label>
          )}
        </div>
        <p className="workspace-note workspace-contract-note">
          Hookstride always signs outbound deliveries. If you choose a bearer
          token or API key, your receiver must verify both the credential and
          Hookstride signature.
        </p>
        <div className="workspace-actions">
          <button className="workspace-button" disabled={busy} type="submit">
            {busy ? "Saving…" : "Save delivery settings →"}
          </button>
        </div>
      </form>
    </section>
  );
}
