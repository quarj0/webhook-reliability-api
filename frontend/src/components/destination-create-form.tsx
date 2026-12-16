"use client";

import Link from "next/link";
import { CircleCheck, CircleX, Globe, Terminal } from "lucide-react";
import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import toast from "react-hot-toast";

import { LiveRecoveryContract } from "@/components/dashboard-recovery-policy";
import type { RecoverySettings } from "@/lib/project-recovery";
import { mappingMatches, parseDeliveryContract } from "@/lib/delivery-contract";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import type { Destination } from "@/lib/types";

type SecretResponse = {
  destination?: Destination;
  signing_secret?: string;
  delivery_contract?: unknown;
  detail?: string;
};
type Feedback = { detail?: string; [key: string]: unknown };
type ProbeResult = {
  endpoint: string;
  url: string;
  reachable: boolean;
  message: string;
};

function isHTTPSReceiverURL(value: string) {
  if (value.length > 500 || !/^https:\/\//i.test(value)) return false;
  try {
    const receiver = new URL(value);
    return Boolean(
      receiver.hostname &&
      !receiver.username &&
      !receiver.password &&
      !value.includes("#"),
    );
  } catch {
    return false;
  }
}

function errorMessage(body: Feedback, fallback: string) {
  const detail = body.detail;
  if (typeof detail === "string") return detail;
  const first = Object.values(body)
    .flat()
    .find((value) => typeof value === "string");
  return typeof first === "string" ? first : fallback;
}

export function DestinationCreateForm({
  projectId,
  reachabilityRequired = false,
  reachabilityAvailable = reachabilityRequired,
  atomicContractAvailable = false,
  transformationsAvailable = true,
  onCreated,
  onCancel,
  onBusyChange,
  beginCreate,
  onCreateSettled,
  interactionLocked = false,
  recovery,
}: {
  projectId: string;
  reachabilityRequired?: boolean;
  reachabilityAvailable?: boolean;
  atomicContractAvailable?: boolean;
  transformationsAvailable?: boolean;
  onCreated: (destination: Destination, signingSecret: string, contractReady?: boolean) => void;
  onCancel?: () => void;
  onBusyChange?: (busy: boolean) => void;
  beginCreate?: () => boolean;
  onCreateSettled?: (knownOutcome: boolean) => void;
  interactionLocked?: boolean;
  recovery?: RecoverySettings | null;
}) {
  const [mode, setMode] = useState<"https" | "local">("https");
  const [enteringTunnelURL, setEnteringTunnelURL] = useState(false);
  const [name, setName] = useState("");
  const [httpsURL, setHTTPSURL] = useState("");
  const [tunnelURL, setTunnelURL] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const [unconfirmed, setUnconfirmed] = useState(false);
  const canSelectRecovery = Boolean(recovery?.included && recovery.available);
  const [autoReplay, setAutoReplay] = useState(Boolean(recovery?.default_enabled));
  const [configureNow, setConfigureNow] = useState(false);
  const [format, setFormat] = useState("envelope");
  const [auth, setAuth] = useState("signed");
  const [mapping, setMapping] = useState("{}");
  const [credential, setCredential] = useState("");
  const atomic = atomicContractAvailable && configureNow;
  const [probe, setProbe] = useState<ProbeResult>();
  const [probeAttempt, setProbeAttempt] = useState(0);
  const [port, setPort] = useState("");
  const [hydrated, setHydrated] = useState(false);
  const urlInput = useRef<HTMLInputElement>(null);
  const portInput = useRef<HTMLInputElement>(null);
  const focusAfterStep = useRef<"port" | "url" | null>(null);
  const titleId = useId();
  const portHelpId = titleId + "-port-help";
  const tunnelHelpId = titleId + "-tunnel-help";
  const urlFieldId = titleId + "-url";
  const probeStatusId = titleId + "-reachability";
  const base = "/api/projects/" + projectId + "/destinations";
  const probeEndpoint = base + "/reachability";
  const url = mode === "local" ? tunnelURL : httpsURL;
  const receiverURL = url.trim();
  const validReceiverURL = isHTTPSReceiverURL(receiverURL);
  const isTunnelURLStep = mode === "local" && enteringTunnelURL;
  const showReceiverForm = mode === "https" || isTunnelURLStep;
  const probeURL =
    reachabilityAvailable && showReceiverForm && validReceiverURL
      ? receiverURL
      : "";
  const feedback =
    probe?.url === probeURL && probe.endpoint === probeEndpoint ? probe : null;
  const checking = Boolean(probeURL && !feedback);
  const showURLStatus =
    reachabilityAvailable || reachabilityRequired || Boolean(receiverURL && !validReceiverURL);
  const urlDescription = isTunnelURLStep
    ? showURLStatus ? `${tunnelHelpId} ${probeStatusId}` : tunnelHelpId
    : showURLStatus ? probeStatusId : undefined;
  const waitingForRequiredProof = reachabilityRequired && !feedback?.reachable;
  const validPort =
    /^\d{1,5}$/.test(port) && Number(port) > 0 && Number(port) <= 65535;
  // The submit button activates only after its client handler is mounted.
  // eslint-disable-next-line react-hooks/set-state-in-effect
  useEffect(() => setHydrated(true), []);

  useEffect(() => {
    if (focusAfterStep.current === "url" && isTunnelURLStep) {
      urlInput.current?.focus();
    } else if (focusAfterStep.current === "port" && mode === "local" && !enteringTunnelURL) {
      portInput.current?.focus();
    }
    focusAfterStep.current = null;
  }, [enteringTunnelURL, isTunnelURLStep, mode]);

  useEffect(() => {
    if (!probeURL) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      let reachable = false;
      let message = "Destination check is unavailable.";
      try {
        const response = await fetch(probeEndpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url: probeURL }),
          signal: controller.signal,
        });
        const data = (await response.json()) as Feedback & {
          reachable?: boolean;
        };
        reachable = response.ok && data.reachable === true;
        message = reachable
          ? "Hookstride reached this URL."
          : errorMessage(
              data,
              response.ok
                ? "Hookstride could not reach this receiver."
                : message,
            );
      } catch {
        // Use the service-unavailable message if the request or response fails.
      }
      if (!controller.signal.aborted) {
        setProbe({
          endpoint: probeEndpoint,
          url: probeURL,
          reachable,
          message,
        });
      }
    }, 650);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [probeAttempt, probeEndpoint, probeURL]);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (
      !showReceiverForm ||
      busy || interactionLocked || pending.current || unconfirmed ||
      waitingForRequiredProof
    )
      return;
    if (!isHTTPSReceiverURL(receiverURL)) {
      toast.error(
        "Enter a public HTTPS URL without credentials or a fragment.",
      );
      return;
    }
    let contract: { payload_format: string; auth_mode: string; field_map: Record<string, unknown>; credential?: string } | undefined;
    if (atomic) {
      try {
        const fields: unknown = format === "mapped" ? JSON.parse(mapping) : {};
        if (!fields || typeof fields !== "object" || Array.isArray(fields) ||
            (format === "mapped" && (Object.keys(fields).length < 1 || Object.keys(fields).length > 24))) throw new Error("mapping");
        if (auth !== "signed" && !/^[!-~]{1,512}$/.test(credential)) throw new Error("credential");
        contract = { payload_format: format, auth_mode: auth, field_map: fields as Record<string, unknown>,
          ...(auth !== "signed" ? { credential } : {}) };
      } catch {
        toast.error("Provide a valid field map and receiver credential for the selected settings.");
        return;
      }
    }
    if (beginCreate && !beginCreate()) return;
    pending.current = true;
    let knownOutcome = false;
    setBusy(true);
    onBusyChange?.(true);
    try {
      const response = await boundedBackendRead<SecretResponse>(signal => fetch(base, {
        method: "POST", signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: name.trim(), url: receiverURL,
          ...(contract ? { delivery_contract: contract } : {}),
          ...(canSelectRecovery ? { auto_replay_enabled: autoReplay } : {}) }),
      }), response => response.json(), 12000);
      if (response && [400, 401, 403, 404, 409, 429].includes(response.status)) {
        knownOutcome = ![409, 429].includes(response.status);
        if (!knownOutcome && onCreateSettled) throw new Error("unconfirmed");
        toast.error("Destination creation rejected. Check the receiver and delivery settings.");
        return;
      }
      const data = response?.data;
      if (!response?.ok || !data?.destination || typeof data.signing_secret !== "string" ||
          !data.signing_secret || !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(data.destination.id))
        throw new Error("unconfirmed");
      const saved = parseDeliveryContract(data.delivery_contract, data.destination.id);
      // Preserve the one-time secret even if a mixed-version backend omitted
      // the contract acknowledgement. The parent will read and verify settings.
      const confirmed = Boolean(contract && saved &&
        saved.payload_format === contract.payload_format && saved.auth_mode === contract.auth_mode &&
        saved.credential_configured === (contract.auth_mode !== "signed") &&
        mappingMatches(saved.field_map, contract.field_map));
      knownOutcome = true;
      if (canSelectRecovery && data.destination.auto_replay_enabled !== autoReplay)
        toast.error("Destination saved, but automatic replay was not confirmed. Check Delivery settings before sending application events.");
      onCreated(data.destination, data.signing_secret, confirmed);
      setCredential("");
      setName("");
      setHTTPSURL("");
      setTunnelURL("");
      setProbe(undefined);
      setAutoReplay(Boolean(recovery?.default_enabled));
    } catch {
      setCredential("");
      setUnconfirmed(true);
      toast.error("Creation could not be confirmed. Reload destinations before trying again.");
    } finally {
      pending.current = false;
      setBusy(false);
      onBusyChange?.(false);
      onCreateSettled?.(knownOutcome);
    }
  }

  return (
    <section className="workspace-card" aria-labelledby={titleId}>
      <div className="workspace-card-head">
        <div>
          <p className="incoming-section-label">STEP 01 · RECEIVER</p>
          <h2 id={titleId}>Add a destination</h2>
          <p>Choose where to receive webhooks.</p>
        </div>
        {onCancel && (
          <button
            type="button"
            className="workspace-button workspace-button-alt"
            onClick={onCancel}
            disabled={busy}
          >
            Cancel
          </button>
        )}
      </div>
      <fieldset className="destination-modes" disabled={busy || interactionLocked}>
        <legend>Receiver type</legend>
        <label>
          <input
            type="radio"
            name={titleId + "-mode"}
            checked={mode === "https"}
            onChange={() => {
              setEnteringTunnelURL(false);
              setMode("https");
            }}
          />
          <Globe size={18} aria-hidden />
          <span>
            <strong>HTTPS receiver</strong>
            <small>Send signed events to a public webhook URL.</small>
          </span>
        </label>
        <label>
          <input
            type="radio"
            name={titleId + "-mode"}
            checked={mode === "local"}
            onChange={() => {
              setEnteringTunnelURL(false);
              setMode("local");
              setProbe(undefined);
            }}
          />
          <Terminal size={18} aria-hidden />
          <span>
            <strong>Local development</strong>
            <small>Receive signed webhooks on your local receiver.</small>
          </span>
        </label>
      </fieldset>
      {interactionLocked && (
        <p role="status" className="workspace-muted">Finish the current destination action before creating another destination.</p>
      )}
      {!showReceiverForm ? (
        <form
          className="destination-local"
          onSubmit={(event) => {
            event.preventDefault();
            if (!hydrated || !validPort || busy || interactionLocked || unconfirmed) return;
            focusAfterStep.current = "url";
            setEnteringTunnelURL(true);
          }}
        >
          <h3>Connect a local receiver</h3>
          <label className="workspace-field">
            <span>Local port</span>
            <input
              ref={portInput}
              inputMode="numeric"
              value={port}
              placeholder="8080"
              aria-describedby={portHelpId}
              aria-invalid={Boolean(port && !validPort)}
              disabled={busy || interactionLocked}
              onChange={(event) => {
                setPort(event.target.value);
                setTunnelURL("");
                setProbe(undefined);
              }}
            />
          </label>
          <p id={portHelpId} className="workspace-muted">
            {port && !validPort
              ? "Use a whole-number port from 1 to 65535."
              : "Enter the port your local app is listening on (1 to 65535)."}
          </p>
          <p className="workspace-muted">Start the tunnel on your machine. Hookstride does not start it for you.</p>
          <ol>
            <li>Start the receiver on the selected port.</li>
            <li>
              Use your preferred tunnel provider on that port. Copy its public
              HTTPS URL with the receiver path.
            </li>
            <li>Save that URL as a destination, then send a signed test.</li>
          </ol>
          <button
            type="submit"
            className="workspace-button"
            disabled={!hydrated || !validPort || busy || interactionLocked || unconfirmed}
          >
            Continue to tunnel URL
          </button>
          {validPort && (
            <details>
              <summary>Show optional Cloudflare Tunnel example</summary>
              <p className="workspace-muted">
                Run this on your machine for a temporary development tunnel.
                For production, use a stable HTTPS receiver.
              </p>
              <pre className="event-json">
                <code>{`cloudflared tunnel --url http://127.0.0.1:${Number(port)}`}</code>
              </pre>
            </details>
          )}
          {!reachabilityRequired && (
            <details>
              <summary>Preview incoming events with the CLI</summary>
              <p>
                For environments with local forwarding enabled, choose a source
                in{" "}
                <Link href={`/dashboard/projects/${projectId}/incoming`}>
                  Connections
                </Link>{" "}
                and use an MFA-verified Control token.
              </p>
              {validPort && (
                <pre className="event-json">
                  <code>{`hookstride --env dev --project ${projectId} listen ${Number(port)} --path /webhooks`}</code>
                </pre>
              )}
              <p className="workspace-muted">
                Use the environment that hosts your source.
              </p>
            </details>
          )}
        </form>
      ) : (
        <form className="workspace-form-grid" onSubmit={create}>
          {isTunnelURLStep && (
            <div className="workspace-full">
              <h3>Enter your tunnel URL</h3>
              <p id={tunnelHelpId} className="workspace-muted">
                Local port {port}. Paste the tunnel provider&apos;s public HTTPS URL, including
                the webhook path. Save it and send a signed test to verify delivery.
              </p>
              <button
                type="button"
                className="workspace-button workspace-button-alt"
                disabled={busy || interactionLocked || unconfirmed}
                onClick={() => {
                  focusAfterStep.current = "port";
                  setEnteringTunnelURL(false);
                  setProbe(undefined);
                }}
              >
                Edit local port
              </button>
            </div>
          )}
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
          <div className="workspace-field">
            <label htmlFor={urlFieldId}>HTTPS webhook URL</label>
            <span className="destination-url-control">
              <input
                id={urlFieldId}
                ref={urlInput}
                type="url"
                required
                maxLength={500}
                value={url}
                aria-describedby={urlDescription}
                onChange={(event) => {
                  const nextURL = event.target.value;
                  if (nextURL.trim() !== receiverURL) setProbe(undefined);
                  if (mode === "local") setTunnelURL(nextURL);
                  else setHTTPSURL(nextURL);
                }}
                placeholder="https://api.example.com/webhooks/hookstride/"
              />
              {(checking || feedback) && (
                <span
                  className="destination-url-icon"
                  data-reachable={feedback?.reachable}
                  aria-hidden="true"
                >
                  {checking ? (
                    <span className="destination-url-spinner" />
                  ) : feedback?.reachable ? (
                    <CircleCheck size={18} />
                  ) : (
                    <CircleX size={18} />
                  )}
                </span>
              )}
            </span>
            {showURLStatus && (
              <div className="destination-url-status workspace-muted">
                <span id={probeStatusId} role="status">
                  {receiverURL && !validReceiverURL
                    ? "Enter the full public HTTPS URL, including the webhook path."
                    : reachabilityAvailable
                      ? checking ? "Checking URL…" : feedback?.message && (
                          feedback.reachable || reachabilityRequired
                            ? feedback.message
                            : feedback.message + " You can still save and send a signed test."
                        )
                      : reachabilityRequired
                        ? "This project requires a live URL check, but the check is unavailable."
                        : null}
                </span>
                {feedback && !feedback.reachable && (
                  <button
                    type="button"
                    className="destination-url-retry"
                    aria-label="Retry reachability check"
                    onClick={() => {
                      urlInput.current?.focus();
                      setProbe(undefined);
                      setProbeAttempt((attempt) => attempt + 1);
                    }}
                  >
                    Retry
                  </button>
                )}
              </div>
            )}
          </div>
          {recovery !== undefined && <fieldset className="workspace-full hs-recovery-policy-bar" disabled={busy || interactionLocked || unconfirmed}>
            <legend>Automatic Outage Replay (Optional)</legend>
            {!canSelectRecovery ? <p>
              {recovery && !recovery.included ? "Manual replay only. Automatic replay is included with Flex and Team." : "Automatic replay is unavailable for this Live destination."}
            </p> : <>
              <label className="workspace-field"><span>Auto-Replay</span>
                <input type="checkbox" checked={autoReplay} onChange={event => setAutoReplay(event.target.checked)} />
              </label>
              {autoReplay && recovery && <LiveRecoveryContract state={recovery} />}
            </>}
          </fieldset>}
          {atomicContractAvailable && (
            <label className="workspace-full destination-delivery-option">
              <input
                type="checkbox"
                checked={configureNow}
                disabled={busy || interactionLocked || unconfirmed}
                onChange={(event) => {
                  setConfigureNow(event.target.checked);
                  setCredential("");
                }}
              />
              <span>Configure delivery before creating</span>
            </label>
          )}
          {atomic && <>
            <fieldset className="workspace-full workspace-form-grid delivery-setup-widget" disabled={busy || interactionLocked || unconfirmed}>
              <div className="workspace-full"><h3>02 · Delivery format</h3><p className="workspace-muted">Save the payload format with the receiver in one operation.</p></div>
              <label className="workspace-field"><span>Payload format</span>
                <select value={format} onChange={event => setFormat(event.target.value)}>
                  <option value="envelope">Standard envelope</option>
                  <option value="raw" disabled={!transformationsAvailable}>Original JSON</option>
                  <option value="mapped" disabled={!transformationsAvailable}>Mapped JSON</option>
                </select>
              </label>
              {format === "mapped" && <label className="workspace-full workspace-field"><span>Field map (JSON)</span>
                <textarea required value={mapping} maxLength={16384} rows={5} spellCheck={false} onChange={event => setMapping(event.target.value)} />
                <button type="button" className="workspace-button workspace-button-alt" onClick={() => setMapping(JSON.stringify({ id: "event.id", status: "payload.status" }, null, 2))}>Use example mapping</button>
              </label>}
            </fieldset>
            <fieldset className="workspace-full workspace-form-grid delivery-setup-widget" disabled={busy || interactionLocked || unconfirmed}>
              <div className="workspace-full"><h3>03 · Receiver authentication</h3><p className="workspace-muted">Every delivery remains signed.</p></div>
              <label className="workspace-field"><span>Destination authorization</span>
                <select value={auth} onChange={event => { setAuth(event.target.value); setCredential(""); }}>
                  <option value="signed">HMAC signature only</option><option value="bearer">Bearer token + signature</option><option value="api_key">API key + signature</option>
                </select>
              </label>
              {auth !== "signed" && <label className="workspace-field"><span>Receiver credential</span><input type="password" autoComplete="off" maxLength={512} required value={credential} onChange={event => setCredential(event.target.value)} /></label>}
            </fieldset>
          </>}
          <p className="workspace-muted workspace-full">{atomic
            ? "The receiver and its delivery settings are created together. Save the signing secret, then send a signed test."
            : "Save your signing secret, configure delivery where supported, then test. Do not send application events before setup is complete."}</p>
          {unconfirmed && <p role="alert" className="workspace-full">Creation unconfirmed. <button type="button" className="workspace-back" onClick={() => window.location.reload()}>Reload destinations</button> before trying again.</p>}
          <div className="workspace-actions workspace-full">
            <button
              className="workspace-button"
              type="submit"
              disabled={
                busy || interactionLocked || unconfirmed ||
                !hydrated ||
                waitingForRequiredProof
              }
            >
              {busy ? "Saving…" : "Add destination →"}
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
