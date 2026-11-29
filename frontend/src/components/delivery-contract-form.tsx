"use client";

import toast from "react-hot-toast";

import { FormEvent, useRef, useState } from "react";
import { needsReceiverCredential, parseDeliveryContract, type DeliveryContract } from "@/lib/delivery-contract";

export function DeliveryContractForm({
  initial,
  projectId,
  destinationId,
  onSaved,
  onFinishLater,
}: {
  initial: DeliveryContract;
  onSaved?: () => void;
  onFinishLater?: () => void;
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
  const [savedMode, setSavedMode] = useState(initial.auth_mode);
  const pending = useRef(false);
  const credentialRequired = needsReceiverCredential(mode, savedMode, configured);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();

    if (pending.current) return;
    if (credentialRequired && !credential) { toast.error("Provide the receiver credential."); return; }
    pending.current = true;
    setBusy(true);
    let field_map: unknown = {};
    try {
      field_map = format === "mapped" ? JSON.parse(mapping) : {};
      if (
        !field_map ||
        typeof field_map !== "object" ||
        Array.isArray(field_map)
      ) {
        throw new Error("Field mapping must be a JSON object.");
      }
    } catch (e) {
      toast.error((e as Error).message);
      pending.current = false;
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
            ...(mode !== "signed" && credential ? { credential } : {}),
          }),
        },
      );
      const payload = (await response.json()) as {
        credential_configured?: boolean;
        detail?: string;
      };
      if (!response.ok)
        throw new Error(payload.detail || "Invalid delivery configuration.");
      const confirmed = parseDeliveryContract(payload, destinationId);
      if (!confirmed || confirmed.payload_format !== format || confirmed.auth_mode !== mode ||
          (mode !== "signed" && !confirmed.credential_configured))
        throw new Error("Delivery settings could not be confirmed. Retry or reopen the saved configuration.");
      setConfigured(confirmed.credential_configured);
      setSavedMode(confirmed.auth_mode);
      setCredential("");
      toast.success("Destination delivery contract saved.");
      onSaved?.();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      pending.current = false;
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
          {onSaved && <p className="incoming-section-label">STEP 03–04 · CONFIGURE DELIVERY</p>}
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

      <form onSubmit={save}>
        <fieldset disabled={busy} className="workspace-form-grid delivery-setup-widget">
          <div className="workspace-full"><h3>03 · Payload format</h3><p className="workspace-muted">Choose the JSON body your receiver expects.</p></div>
          <label className="workspace-field">
            <span>Payload format</span>
            <select value={format} onChange={(e) => setFormat(e.target.value)}>
              <option value="envelope">Standard signed envelope</option>
              <option value="raw">Original JSON payload</option>
              <option value="mapped">Mapped JSON payload</option>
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
        </fieldset>
        <fieldset disabled={busy} className="workspace-form-grid delivery-setup-widget">
          <div className="workspace-full"><h3>04 · Receiver authentication</h3><p className="workspace-muted">HMAC is always applied. Add receiver authentication only if needed.</p></div>
          <label className="workspace-field">
            <span>Destination authorization</span>
            <select value={mode} onChange={(e) => { setMode(e.target.value); setCredential(""); }}>
              <option value="signed">Hookstride HMAC signed request</option>
              <option value="bearer">Bearer token + HMAC signed request</option>
              <option value="api_key">X-Api-Key + HMAC signed request</option>
            </select>
          </label>
          {mode !== "signed" && (
            <label className="workspace-field workspace-full">
              <span>Receiver credential</span>
              <input
                value={credential}
                type="password"
                autoComplete="off"
                required={credentialRequired}
                maxLength={512}
                placeholder={
                  !credentialRequired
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
        </fieldset>
        <p className="workspace-note workspace-contract-note">
          Hookstride always signs outbound deliveries. If you choose a bearer
          token or API key, your receiver must verify both the credential and
          Hookstride signature.
        </p>
        <div className="workspace-actions">
          <button className="workspace-button" disabled={busy} type="submit">
            {busy ? "Saving…" : onSaved ? "Save and continue to test →" : "Save delivery settings →"}
          </button>
          {onFinishLater && <button type="button" className="workspace-button workspace-button-alt" disabled={busy} onClick={onFinishLater}>Finish setup later</button>}
        </div>
      </form>
    </section>
  );
}
