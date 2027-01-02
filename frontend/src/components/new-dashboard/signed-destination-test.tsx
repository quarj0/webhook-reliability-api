"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { X } from "lucide-react";
import { QUICK_TEST_WORKFLOW, matchedSessionTestReceipt, matchesSessionTestCapability, testReadinessMessage } from "@/lib/dashboard-test-studio";

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const primary = "rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white disabled:opacity-50";
const secondary = "rounded-lg border border-zinc-700 px-3 py-2 text-xs text-zinc-200 disabled:opacity-50";

export function SignedDestinationTest({ projectId, destinationId, destinationName, requestId, onAccepted, onClose }: {
  projectId: string; destinationId: string; destinationName: string; requestId: string;
  onAccepted: () => void; onClose: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const [error, setError] = useState("");
  const inFlight = useRef(false);
  const [readiness, setReadiness] = useState("checking");
  const [probe, setProbe] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    async function check() {
      try {
        const response = await fetch(
          `/api/projects/${projectId}/destinations/${destinationId}/go-test?workflow=${QUICK_TEST_WORKFLOW}`,
          {method:"GET", cache:"no-store", credentials:"same-origin",
            signal:AbortSignal.any([controller.signal, AbortSignal.timeout(10_000)])},
        );
        const value = await response.json().catch(() => null);
        if (!controller.signal.aborted) setReadiness(response.status === 200
          && matchesSessionTestCapability(value, projectId, destinationId, QUICK_TEST_WORKFLOW)
          ? "ready" : testReadinessMessage(response.status, value));
      } catch { if (!controller.signal.aborted) setReadiness(testReadinessMessage(503)); }
    }
    void check();
    return () => controller.abort();
  }, [projectId, destinationId, probe]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (inFlight.current || result || readiness !== "ready") return;
    if (!uuid.test(requestId)) {
      setError("The test request identity is invalid.");
      return;
    }
    setError("");
    inFlight.current = true;
    setBusy(true);
    try {
      const response = await fetch(`/api/projects/${projectId}/destinations/${destinationId}/go-test`, {
        method: "POST",
        cache: "no-store",
        credentials: "same-origin",
        signal: AbortSignal.timeout(10000),
        headers: {"Content-Type":"application/json"},
        body: JSON.stringify({request_id: requestId}),
      });
      const data = await response.json().catch(() => null);
      const accepted = response.status === 202
        && matchedSessionTestReceipt(data, projectId, destinationId, requestId, QUICK_TEST_WORKFLOW);
      if (accepted) {
        setResult(accepted);
        onAccepted();
      } else if (response.status >= 500 || response.status === 202) {
        setError("Test confirmation is unavailable. Retry this same test, or check the Delivery Inspector before starting another.");
      } else {
        setError(typeof data?.detail === "string" ? data.detail : "The test was not accepted.");
      }
    } catch {
      setError("Test confirmation is unavailable. Retry this same test, or check the Delivery Inspector before starting another.");
    } finally {
      setBusy(false);
      inFlight.current = false;
    }
  }

  return <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
    <form role="dialog" aria-modal="true" aria-label="Send signed test event" onSubmit={submit}
      className="w-full max-w-md space-y-4 rounded-xl border border-zinc-800 bg-[#111113] p-5">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-sm font-semibold text-zinc-100">Test {destinationName}</h3>
        <button type="button" aria-label="Close test dialog" disabled={busy} onClick={onClose}><X className="h-4 w-4 text-zinc-400"/></button>
      </div>
      {result ? <div role="status" className="space-y-2 text-xs text-zinc-200">
        <p>Signed test accepted for delivery. This does not confirm that the receiver has accepted it.</p>
        <p>Event ID: <code className="break-all text-indigo-300">{result}</code></p>
        <p>Check Delivery Inspector for the receiver outcome.</p>
      </div> : <>
        <p className="text-xs text-zinc-400">Send a real signed webhook.test event to this Production destination. This small fixed test uses one credit from your allowance.</p>
        {readiness === "checking" ? <p role="status" className="text-xs text-zinc-400">Checking live test authorization…</p>
          : readiness === "ready" ? <p className="text-xs text-zinc-400">Your signed-in project role authorizes this test.</p>
          : <p role="status" className="text-xs text-zinc-400">{readiness} <button type="button"
              className="text-indigo-300 underline" onClick={() => { setReadiness("checking"); setProbe(value => value+1); }}>Check again</button></p>}
        {error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
      </>}
      <div className="flex justify-end gap-2">
        <button type="button" disabled={busy} className={secondary} onClick={onClose}>{result ? "Done" : "Cancel"}</button>
        {!result && <button type="submit" disabled={busy || readiness !== "ready"} className={primary}>{busy ? "Sending…" : "Send signed test"}</button>}
      </div>
    </form>
  </div>;
}
