"use client";

import toast from "react-hot-toast";

import { FormEvent, useRef, useState } from "react";
import { DeliveryPayloadPreview } from "@/components/delivery-payload-preview";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { mappingMatches, needsReceiverCredential, parseDeliveryContract, type DeliveryContract } from "@/lib/delivery-contract";

export function DeliveryContractForm({
  initial,
  projectId,
  destinationId,
  transformationsAvailable = true,
  onSaved,
  onFinishLater,
}: {
  initial: DeliveryContract;
  onSaved?: () => void;
  onFinishLater?: () => void;
  projectId: string;
  destinationId: string;
  transformationsAvailable?: boolean;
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
  const [unconfirmed, setUnconfirmed] = useState(false);
  const pending = useRef(false);
  const credentialRequired = needsReceiverCredential(mode, savedMode, configured);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();

    if (pending.current || unconfirmed) return;
    if (credentialRequired && !credential) { toast.error("Provide the receiver credential."); return; }
    pending.current = true;
    setBusy(true);
    let field_map: Record<string, unknown> = {};
    try {
      const parsed: unknown = format === "mapped" ? JSON.parse(mapping) : {};
      if (
        !parsed ||
        typeof parsed !== "object" ||
        Array.isArray(parsed)
      ) {
        throw new Error("Field mapping must be a JSON object.");
      }
      field_map = parsed as Record<string, unknown>;
      if (format === "mapped" && (Object.keys(field_map).length < 1 || Object.keys(field_map).length > 24))
        throw new Error("Provide 1 to 24 mapped fields.");
    } catch (e) {
      toast.error((e as Error).message);
      pending.current = false;
      setBusy(false);
      return;
    }
    try {
      const response = await boundedBackendRead(signal => fetch(
        "/api/control/projects/" +
          projectId +
          "/destinations/" +
          destinationId +
          "/delivery",
        {
          method: "POST",
          signal,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            payload_format: format,
            field_map,
            auth_mode: mode,
            ...(mode !== "signed" && credential ? { credential } : {}),
          }),
        },
      ), result => result.json(), 8000);
      if (response && [400, 422].includes(response.status)) {
        toast.error("Invalid delivery configuration. Check the field mapping and receiver credential.");
        return;
      }
      const confirmed = parseDeliveryContract(response?.data, destinationId);
      if (!response?.ok || !confirmed || confirmed.payload_format !== format ||
          confirmed.auth_mode !== mode || !mappingMatches(confirmed.field_map, field_map) ||
          confirmed.credential_configured !== (mode !== "signed"))
        throw new Error("unconfirmed");
      setConfigured(confirmed.credential_configured);
      setSavedMode(confirmed.auth_mode);
      setCredential("");
      toast.success("Destination delivery contract saved.");
      onSaved?.();
    } catch {
      setCredential("");
      setUnconfirmed(true);
      toast.error("Save could not be confirmed. Reopen the saved settings before changing or testing this receiver.");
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
        <fieldset disabled={busy || unconfirmed} className="workspace-form-grid delivery-setup-widget">
          <div className="workspace-full"><h3>03 · Payload format</h3><p className="workspace-muted">Choose the JSON body your receiver expects.</p></div>
          <label className="workspace-field">
            <span>Payload format</span>
            <select value={format} onChange={(e) => setFormat(e.target.value)}>
              <option value="envelope">Standard signed envelope</option>
              <option value="raw" disabled={!transformationsAvailable}>Original JSON payload</option>
              <option value="mapped" disabled={!transformationsAvailable}>Mapped JSON payload</option>
            </select>
          </label>
          {format === "mapped" && (
            <label className="workspace-field workspace-full">
              <span>Field map (JSON)</span>
              <span className="workspace-muted">Map 1–24 fields to event.id, event.type, event.created_at, payload paths or scalar constants. No scripts.</span>
              <textarea
                className="workspace-contract-json"
                value={mapping}
                rows={9}
                spellCheck={false}
                maxLength={16384}
                readOnly={!transformationsAvailable}
                onChange={(e) => setMapping(e.target.value)}
              />
              {transformationsAvailable && <button type="button" className="workspace-button workspace-button-alt" onClick={() => setMapping(JSON.stringify({ id: "event.id", status: "payload.status", source: { const: "hookstride" } }, null, 2))}>Use example mapping</button>}
            </label>
          )}
          {!transformationsAvailable && <p className="workspace-muted">Flex and Team include original and mapped JSON.</p>}
        </fieldset>
        <fieldset disabled={busy || unconfirmed} className="workspace-form-grid delivery-setup-widget">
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
        {unconfirmed && <p role="alert" className="workspace-muted">The saved configuration is unknown. Reopen Delivery settings before testing. The receiver already exists.</p>}
        <div className="workspace-actions">
          <button className="workspace-button" disabled={busy || unconfirmed} type="submit">
            {busy ? "Saving…" : onSaved ? "Save and continue to test →" : "Save delivery settings →"}
          </button>
          {unconfirmed && !onFinishLater && <button type="button" className="workspace-button workspace-button-alt" onClick={() => window.location.reload()}>Reload settings</button>}
          {onFinishLater && <button type="button" className="workspace-button workspace-button-alt" disabled={busy} onClick={onFinishLater}>Finish setup later</button>}
        </div>
      </form>
      {!busy && !unconfirmed && (transformationsAvailable || format === "envelope") && (
        <DeliveryPayloadPreview projectId={projectId} format={format} mapping={mapping} />
      )}
    </section>
  );
}
