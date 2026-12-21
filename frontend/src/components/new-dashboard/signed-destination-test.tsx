"use client";

import { useRef, useState, type FormEvent } from "react";
import { X } from "lucide-react";

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const keyFormat = /^whrks?_[a-f0-9]{16}_[A-Za-z0-9_-]{43}$/;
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

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (inFlight.current || result) return;
    const input = event.currentTarget.elements.namedItem("delivery_key") as HTMLInputElement;
    const key = input.value.trim();
    input.value = "";
    if (!keyFormat.test(key) || !uuid.test(requestId)) {
      setError("Enter a valid active project delivery API key.");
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
        headers: {"Content-Type":"application/json", "X-Hookstride-Delivery-Key": key},
        body: JSON.stringify({request_id: requestId}),
      });
      const data = await response.json().catch(() => null);
      if (response.status === 202 && typeof data?.id === "string" && uuid.test(data.id)) {
        setResult(data.id);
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
        <p className="text-xs text-zinc-400">Send a real signed webhook.test event to this Production destination. A test uses one event from your allowance.</p>
        <label className="block space-y-1 text-xs text-zinc-400">Project delivery API key
          <input name="delivery_key" type="password" autoComplete="off" maxLength={66} required disabled={busy}
            placeholder="whrk_…" className="w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-xs text-zinc-100"/>
        </label>
        {error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
      </>}
      <div className="flex justify-end gap-2">
        <button type="button" disabled={busy} className={secondary} onClick={onClose}>{result ? "Done" : "Cancel"}</button>
        {!result && <button type="submit" disabled={busy} className={primary}>{busy ? "Sending…" : "Send signed test"}</button>}
      </div>
    </form>
  </div>;
}
