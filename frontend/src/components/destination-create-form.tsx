"use client";

import Link from "next/link";
import { CircleCheck, CircleX, Globe, Terminal } from "lucide-react";
import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import toast from "react-hot-toast";

import type { Destination } from "@/lib/types";

type SecretResponse = {
  destination?: Destination;
  signing_secret?: string;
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
  reachabilityRequired,
  onCreated,
  onCancel,
  onBusyChange,
  interactionLocked = false,
}: {
  projectId: string;
  reachabilityRequired?: boolean;
  onCreated: (destination: Destination, signingSecret: string) => void;
  onCancel?: () => void;
  onBusyChange?: (busy: boolean) => void;
  interactionLocked?: boolean;
}) {
  const [mode, setMode] = useState<"https" | "local">("https");
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [probe, setProbe] = useState<ProbeResult>();
  const [probeAttempt, setProbeAttempt] = useState(0);
  const [port, setPort] = useState("");
  const [hydrated, setHydrated] = useState(false);
  const urlInput = useRef<HTMLInputElement>(null);
  const titleId = useId();
  const urlFieldId = titleId + "-url";
  const probeStatusId = titleId + "-reachability";
  const base = "/api/projects/" + projectId + "/destinations";
  const probeEndpoint = base + "/reachability";
  const receiverURL = url.trim();
  const probeURL =
    reachabilityRequired && mode === "https" && isHTTPSReceiverURL(receiverURL)
      ? receiverURL
      : "";
  const feedback =
    probe?.url === probeURL && probe.endpoint === probeEndpoint ? probe : null;
  const checking = Boolean(probeURL && !feedback);
  const validPort =
    /^\d{1,5}$/.test(port) && Number(port) > 0 && Number(port) <= 65535;
  // The submit button activates only after its client handler is mounted.
  // eslint-disable-next-line react-hooks/set-state-in-effect
  useEffect(() => setHydrated(true), []);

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
      mode !== "https" ||
      busy || interactionLocked ||
      (reachabilityRequired && !feedback?.reachable)
    )
      return;
    if (!isHTTPSReceiverURL(receiverURL)) {
      toast.error(
        "Enter a public HTTPS URL without credentials or a fragment.",
      );
      return;
    }
    setBusy(true);
    onBusyChange?.(true);
    try {
      const response = await fetch(base, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: name.trim(), url: receiverURL }),
      });
      const data = (await response.json()) as SecretResponse;
      if (!response.ok || !data.destination) {
        toast.error(errorMessage(data, "Could not create destination."));
        return;
      }
      onCreated(data.destination, data.signing_secret ?? "");
      setName("");
      setUrl("");
      setProbe(undefined);
    } catch {
      toast.error("Could not connect to the destination service.");
    } finally {
      setBusy(false);
      onBusyChange?.(false);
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
            onChange={() => setMode("https")}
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
      {mode === "local" ? (
        <div className="destination-local">
          <h3>Connect a local receiver</h3>
          <label className="workspace-field">
            <span>Local port</span>
            <input
              inputMode="numeric"
              pattern="[0-9]{1,5}"
              value={port}
              placeholder="8080"
              onChange={(event) => setPort(event.target.value)}
              maxLength={5}
            />
          </label>
          <ol>
            <li>Start the receiver on the selected port.</li>
            <li>
              Use your preferred tunnel provider on that port. Copy its public
              HTTPS URL with the receiver path.
            </li>
            <li>Save that URL as a destination, then send a signed test.</li>
          </ol>
          <button
            type="button"
            className="workspace-button"
            onClick={() => setMode("https")}
          >
            Enter the tunnel URL
          </button>
          {validPort && (
            <details>
              <summary>Show optional Cloudflare Tunnel example</summary>
              <p className="workspace-muted">
                If you use Cloudflare Tunnel, this command starts a tunnel to
                your port.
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
        </div>
      ) : (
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
                aria-describedby={
                  reachabilityRequired ? probeStatusId : undefined
                }
                onChange={(event) => {
                  const nextURL = event.target.value;
                  if (nextURL.trim() !== receiverURL) setProbe(undefined);
                  setUrl(nextURL);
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
            {reachabilityRequired && (
              <div className="destination-url-status workspace-muted">
                <span id={probeStatusId} role="status">
                  {checking ? "Checking URL…" : feedback?.message}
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
          <p className="workspace-muted workspace-full">
            Next, save your one-time signing secret, configure the delivery format
            and authentication where supported, then send a signed test. Your
            destination is created before these settings can be saved; do not
            send application events to it until setup is complete.
          </p>
          <div className="workspace-actions workspace-full">
            <button
              className="workspace-button"
              type="submit"
              disabled={
                busy || interactionLocked ||
                checking ||
                !hydrated ||
                (reachabilityRequired && !feedback?.reachable)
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
