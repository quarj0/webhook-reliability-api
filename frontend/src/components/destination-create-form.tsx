"use client";

import Link from "next/link";
import { CircleCheck, CircleX, Globe, Terminal } from "lucide-react";
import { useEffect, useId, useState, type FormEvent } from "react";
import toast from "react-hot-toast";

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

export function DestinationCreateForm({ projectId, reachabilityRequired, onCreated, onCancel }: {
  projectId: string;
  reachabilityRequired?: boolean;
  onCreated: (destination: Destination, signingSecret: string) => void;
  onCancel?: () => void;
}) {
  const [mode, setMode] = useState<"https" | "local">("https");
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const [probe, setProbe] = useState<{ url: string; reachable: boolean; message: string }>();
  const [port, setPort] = useState("3000");
  const [hydrated, setHydrated] = useState(false);
  const titleId = useId();
  const base = "/api/projects/" + projectId + "/destinations";
  const receiverURL = url.trim();
  const feedback = probe?.url === receiverURL ? probe : null;
  const validPort = /^\d{1,5}$/.test(port) && Number(port) > 0 && Number(port) <= 65535;
  // The submit button activates only after its client handler is mounted.
  // eslint-disable-next-line react-hooks/set-state-in-effect
  useEffect(() => setHydrated(true), []);

  async function checkReceiver() {
    if (checking || busy) return;
    setChecking(true);
    setProbe(undefined);
    try {
      const response = await fetch(base + "/reachability", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: receiverURL }),
      });
      const data = (await response.json()) as Feedback & { reachable?: boolean };
      const reachable = response.ok && data.reachable === true;
      setProbe({ url: receiverURL, reachable, message: reachable ? "Hookstride reached this URL."
        : errorMessage(data, response.ok ? "Hookstride could not reach this receiver."
          : "Destination check is unavailable.") });
    } catch {
      setProbe({ url: receiverURL, reachable: false, message: "Destination check is unavailable." });
    } finally {
      setChecking(false);
    }
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (mode !== "https" || busy || (reachabilityRequired && !feedback?.reachable)) return;
    setBusy(true);
    try {
      const receiver = new URL(url.trim());
      if (receiver.protocol !== "https:" || receiver.username || receiver.password || receiver.hash) {
        toast.error("Enter a public HTTPS URL without credentials or a fragment.");
        return;
      }
      const response = await fetch(base, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: name.trim(), url: url.trim() }),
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
    }
  }

  return (
    <section
      className="workspace-card"
      aria-labelledby={titleId}
    >
      <div className="workspace-card-head">
        <div>
          <h2 id={titleId}>Add a destination</h2>
          <p>Choose where to receive webhooks.</p>
        </div>
        {onCancel && <button type="button" className="workspace-button workspace-button-alt" onClick={onCancel} disabled={busy}>Cancel</button>}
      </div>
      <fieldset className="destination-modes" disabled={busy}>
        <legend>Receiver type</legend>
        <label>
          <input type="radio" name={titleId + "-mode"} checked={mode === "https"}
            onChange={() => setMode("https")}/>
          <Globe size={18} aria-hidden/>
          <span><strong>HTTPS receiver</strong><small>Send signed events to a public webhook URL.</small></span>
        </label>
        <label>
          <input type="radio" name={titleId + "-mode"} checked={mode === "local"}
            onChange={() => setMode("local")}/>
          <Terminal size={18} aria-hidden/>
          <span><strong>Local development</strong><small>Receive signed webhooks on your local receiver.</small></span>
        </label>
      </fieldset>
      {mode === "local" ? (
        <div className="destination-local">
          <h3>Connect a local receiver</h3>
          <label className="workspace-field">
            <span>Local port</span>
            <input inputMode="numeric" pattern="[0-9]{1,5}" value={port}
              onChange={(event) => setPort(event.target.value)} maxLength={5} />
          </label>
          <ol>
            <li>Start the receiver on the selected port.</li>
            <li>Run an HTTPS tunnel on that port and copy its public URL with the receiver path.</li>
            <li>Save that URL as a destination, then send a signed test.</li>
          </ol>
          {validPort && <pre className="event-json"><code>{`cloudflared tunnel --url http://127.0.0.1:${Number(port)}`}</code></pre>}
          <button type="button" className="workspace-button" onClick={() => setMode("https")}>
            Enter the tunnel URL
          </button>
          {!reachabilityRequired && <details>
            <summary>Preview incoming events with the CLI</summary>
            <p>For environments with local forwarding enabled, choose a source in{" "}
              <Link href={`/dashboard/projects/${projectId}/incoming`}>Connections</Link> and use an MFA-verified Control token.</p>
            {validPort && <pre className="event-json"><code>{`hookstride --env dev --project ${projectId} listen ${Number(port)} --path /webhooks`}</code></pre>}
            <p className="workspace-muted">Use the environment that hosts your source.</p>
          </details>}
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
        <label className="workspace-field">
          <span>HTTPS webhook URL</span>
          <input
            type="url"
            required
            value={url}
            onChange={(e) => { setUrl(e.target.value); setProbe(undefined); }}
            placeholder="https://api.example.com/webhooks/hookstride/"
          />
        </label>
        {reachabilityRequired && (
          <div className="workspace-actions workspace-full">
            <button type="button" className="workspace-button workspace-button-alt"
              disabled={!hydrated || !receiverURL || busy || checking} onClick={() => void checkReceiver()}>
              {checking ? "Checking URL…" : "Check URL"}
            </button>
            <span role="status" className={feedback?.reachable ? "workspace-note" : "workspace-muted"}>
              {feedback?.reachable ? <CircleCheck size={16} aria-hidden="true" /> :
                feedback ? <CircleX size={16} aria-hidden="true" /> : null} {feedback?.message}
            </span>
          </div>
        )}
        <p className="workspace-muted workspace-full">
          Save the signing secret after creation. Configure your receiver to verify the signature,
          then send a test event and check Delivery logs. Hookstride retries temporary delivery failures.
        </p>
        <div className="workspace-actions workspace-full">
          <button
            className="workspace-button"
            type="submit"
            disabled={busy || checking || !hydrated || (reachabilityRequired && !feedback?.reachable)}
          >
            {busy ? "Saving…" : "Add destination →"}
          </button>
        </div>
      </form>
      )}
    </section>
  );
}
