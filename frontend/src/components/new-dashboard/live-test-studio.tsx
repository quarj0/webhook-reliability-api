"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Send } from "lucide-react";
import { useStudioDraft } from "./use-studio-draft";
import { matchedStudioReceipt, matchesSessionTestCapability, testReadinessMessage, TEST_STUDIO_WORKFLOW, validStudioDraft } from "@/lib/dashboard-test-studio";

type Target = { id: string; name: string; status: string; transport: string | null; signingProtocol?: string | null };
type Attempt = { id: string; draft: string };
const uid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const control = "w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 font-mono text-zinc-200 disabled:opacity-60";
const primary = "w-full rounded-lg bg-indigo-600 py-2.5 font-medium text-white hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-50";
const unconfirmed = "The test may have been accepted. Retry the same event, or check Delivery Inspector first.";

export function LiveTestStudio({
  project, identity, role, phase, targets, available, canAdd, onAdd, onSources, onAccepted, onInspect,
}: {
  project: string; identity: string; role: string; phase: "loading" | "ready" | "unavailable";
  targets: Target[]; available: boolean; canAdd: boolean; onAdd: () => void; onSources: () => void;
  onAccepted: () => void; onInspect: (eventId?: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [eventId, setEventId] = useState("");
  const [error, setError] = useState("");
  const [canReset, setCanReset] = useState(false);
  const [capability, setCapability] = useState({target: "", phase: "idle"});
  const [probe, setProbe] = useState(0);
  const inFlight = useRef<AbortController | null>(null);
  useEffect(() => () => inFlight.current?.abort(), []);
  const storageKey = "hookstride:production-test-studio:v1:" + identity + ":" + project;
  const eligible = targets.filter(target => target.status === "Active" && target.transport === "http");
  const canManage = ["owner", "admin", "developer"].includes(role);
  const configuration = useStudioDraft(identity, project, canManage, eligible.map(target => target.id));
  const {destination:picked, event_type:eventType, payload_json:payload} = configuration.draft;
  const chosen = eligible.find(target => target.id === picked);
  const selected = chosen?.id ?? "";
  const scopeKey = project + ":" + selected + ":" + identity + ":" + role;
  const readiness = capability.target === scopeKey ? capability.phase : "checking";
  const canCheck = canManage && available && phase === "ready" && Boolean(selected) && Boolean(identity);
  const canSend = canCheck && readiness === "ready";
  useEffect(() => {
    if (!canCheck) return;
    const controller = new AbortController();
    const check = async () => {
      try {
        const response = await fetch(
          `/api/projects/${project}/destinations/${selected}/go-test?workflow=${TEST_STUDIO_WORKFLOW}`,
          {method:"GET", cache:"no-store", credentials:"same-origin",
            signal:AbortSignal.any([controller.signal, AbortSignal.timeout(10_000)])},
        );
        const body = await response.json().catch(() => null);
        if (!controller.signal.aborted) setCapability({target:scopeKey,
          phase:response.status === 200 && matchesSessionTestCapability(body, project, selected, TEST_STUDIO_WORKFLOW)
            ? "ready" : testReadinessMessage(response.status)});
      } catch {
        if (!controller.signal.aborted) setCapability({target:scopeKey,phase:testReadinessMessage(503)});
      }
    };
    void check();
    return () => controller.abort();
  }, [canCheck, project, selected, scopeKey, probe]);
  const signing = chosen?.signingProtocol === "standard_webhooks" ? "Standard Webhooks signature" : "Hookstride HMAC signature";

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canSend || !chosen || inFlight.current || eventId) return;
    const kind = eventType.trim();
    if (!validStudioDraft(kind, payload)) { setError("Enter an event type (1–160 printable characters) and valid JSON up to 256 KiB."); return; }

    const controller = new AbortController();
    inFlight.current = controller;
    setBusy(true);
    setError("");
    setCanReset(false);
    let started = false;
    let prior: Attempt | undefined;
    try {
      // Save the explicitly edited preference without changing the dispatch identity.
      // Preference failure does not block an authorized test; status remains visible.
      await configuration.save();
      if (controller.signal.aborted) return;
      // Persist only opaque retry metadata, never the event payload or any credential.
      const data = new TextEncoder().encode(JSON.stringify([chosen.id, kind, payload]));
      const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
      const draft = Array.from(hash, b => b.toString(16).padStart(2, "0")).join("");
      if (controller.signal.aborted) return;
      const saved = sessionStorage.getItem(storageKey);
      if (saved) {
        const decoded = JSON.parse(saved) as Attempt;
        if (!uid.test(decoded.id) || !/^[a-f0-9]{64}$/.test(decoded.draft)) throw Error("Invalid retry record");
        if (decoded.draft !== draft) {
          setError("An earlier request has an unconfirmed result. Restore the same destination, event type and payload to retry it.");
          setCanReset(true);
          return;
        }
        prior = decoded;
      }
      const requestId = prior?.id ?? crypto.randomUUID();
      sessionStorage.setItem(storageKey, JSON.stringify({ id: requestId, draft }));
      started = true;
      const response = await fetch(`/api/projects/${project}/destinations/${chosen.id}/go-test`, {
        method: "POST", cache: "no-store", credentials: "same-origin",
        signal: AbortSignal.any([controller.signal, AbortSignal.timeout(10_000)]),
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ request_id: requestId, workflow: TEST_STUDIO_WORKFLOW, event_type: kind, payload_json: payload }),
      });
      const result = await response.json().catch(() => null);
      if (controller.signal.aborted) return;
      const received = response.status === 202 && matchedStudioReceipt(result, project, chosen.id, requestId);
      if (received) {
        sessionStorage.removeItem(storageKey);
        setEventId(received);
        onAccepted();
      } else if (response.status < 500 && response.status !== 202) {
        if (!prior) sessionStorage.removeItem(storageKey);
        setError(typeof result?.detail === "string" ? result.detail : "The test was not accepted.");
        setCanReset(Boolean(prior));
      } else {
        setError(unconfirmed);
        setCanReset(true);
      }
    } catch {
      if (controller.signal.aborted) return;
      setError(started ? unconfirmed : "Test retry information could not be saved in this browser. Nothing was sent.");
      setCanReset(started);
    } finally {
      inFlight.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return <form className="grid grid-cols-1 gap-6 text-xs lg:grid-cols-3" onSubmit={submit}>
    <fieldset className="min-w-0 space-y-4 rounded-xl border border-zinc-800/90 bg-[#111113] p-5" disabled={busy || configuration.loading}>
      <h2 className="text-sm font-semibold text-zinc-100">Delivery Parameters</h2>
      {phase === "loading" ? <p role="status" className="text-zinc-400">Loading eligible destinations…</p>
        : phase === "unavailable" ? <p role="status" className="text-zinc-400">Destination inventory could not be verified. Reload this page to retry.</p>
        : eligible.length ? <label className="block space-y-1 text-zinc-400">Target Destination
          <select aria-label="Target Destination" value={chosen?.id ?? ""} onChange={e => { setCapability({target:"",phase:"idle"}); configuration.edit("destination", e.target.value); }} className={control}>
            <option value="">Choose an active receiver</option>
            {eligible.map(target => <option key={target.id} value={target.id}>{target.name}</option>)}
          </select>
          {picked && !chosen && <span className="block text-amber-300">The selected receiver is no longer active. Choose another receiver.</span>}
        </label> : <div className="rounded-lg border border-dashed border-zinc-800 p-3 text-zinc-300">
          No active HTTP destinations. Paused destinations and Polling Streams do not receive a Studio test.
          {canAdd && <button type="button" className="ml-2 text-indigo-300 underline" onClick={onAdd}>Add destination</button>}
        </div>}

      <div className="space-y-1 text-zinc-400">
        <span>Originating Source</span>
        <p className="rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-zinc-200">Direct API</p>
        <p>Studio sends directly to this receiver. To test an inbound provider or routing, send a request from its <button type="button" onClick={onSources} className="text-indigo-300 underline">source setup</button>.</p>
      </div>
      <label className="block space-y-1 text-zinc-400">Event Type
        <input aria-label="Event Type" value={eventType} onChange={e => configuration.edit("event_type", e.target.value)} maxLength={160} required className={control} />
      </label>
      {canCheck && !eventId && <div className="space-y-1 text-zinc-400">
        {readiness === "checking" ? <p role="status">Checking live test authorization…</p>
          : readiness === "ready" ? <p>Your signed-in project role authorizes this test. A real test uses your project's event allowance under current workspace billing terms.</p>
          : <p role="status">{readiness} <button type="button"
              className="text-indigo-300 underline" onClick={() => { setCapability({target:scopeKey,phase:"checking"}); setProbe(value => value+1); }}>
              Check again</button></p>}
      </div>}
      {phase === "ready" && !canManage && <p className="text-zinc-400">Your project role can view destinations but cannot dispatch a test.</p>}
      {phase === "ready" && canManage && available && !identity && <p className="text-zinc-400">Your verified account identifier is not available yet. Destinations can be viewed, but dispatch is disabled until the account refreshes.</p>}
      {phase === "ready" && canManage && !available && <p className="text-zinc-400">Production test dispatch is not available from this project’s current delivery runtime.</p>}
      {configuration.message && <div className="space-y-1 text-zinc-400">
        <p role="status">{configuration.message}</p>
        {configuration.canSave && <button type="button" className="text-indigo-300 underline" onClick={() => void configuration.save()}>Save configuration</button>}
      </div>}
      {error && <p role="alert" className="text-rose-300">{error}</p>}
      {canReset && <div className="flex flex-wrap gap-3">
        <button type="button" className="text-indigo-300 underline" onClick={() => onInspect()}>Open Delivery Inspector</button>
        <button type="button" className="text-zinc-300 underline" onClick={() => {
          try {
            sessionStorage.removeItem(storageKey);
            setCanReset(false);
            setError("A new submission will be a separate event.");
          } catch { setError("This browser did not clear the previous request."); }
        }}>Clear retry after checking</button>
      </div>}
      {eventId ? <div role="status" className="space-y-2 text-zinc-300">
        <p>Signed test accepted for delivery. This is not a receiver confirmation.</p>
        <p>Event ID: <code className="break-all text-indigo-300">{eventId}</code></p>
        <button type="button" className="text-indigo-300 underline" onClick={() => onInspect(eventId)}>Inspect event</button>
        <button type="button" className="ml-3 text-zinc-300 underline" onClick={() => setEventId("")}>Send another</button>
      </div> : <button type="submit" disabled={!canSend} className={primary}>
        <span className="flex items-center justify-center gap-1.5"><Send className="h-3.5 w-3.5" aria-hidden="true" />
          {busy ? "Sending…" : "Dispatch Signed Test Event"}</span>
      </button>}
    </fieldset>
    <label className="flex min-w-0 flex-col space-y-2 rounded-xl border border-zinc-800/90 bg-[#111113] p-5 lg:col-span-2">
      <span className="flex flex-wrap justify-between gap-2 font-mono text-[11px] uppercase text-zinc-400">
        JSON Event Payload {chosen && <span className="text-emerald-400">{signing}</span>}
      </span>
      <textarea aria-label="JSON Event Payload" rows={14} value={payload} disabled={busy || configuration.loading} spellCheck={false}
        maxLength={256 * 1024} onChange={e => configuration.edit("payload_json", e.target.value)}
        className="w-full flex-1 rounded-lg border border-zinc-800 bg-[#09090b] p-3.5 font-mono text-emerald-300 focus:outline-none focus:border-indigo-500/60" />
    </label>
  </form>;
}
