"use client";

import { useRef, useState } from "react";
import { readRate } from "@/lib/destination-rate";

export function DestinationRate({project, destination, editable}: {
  project: string; destination: string; editable: boolean;
}) {
  const [snapshot, setSnapshot] = useState<ReturnType<typeof readRate>>(null);
  const [input, setInput] = useState("");
  const [message, setMessage] = useState("");
  const locked = useRef(false);
  const [busy, setBusy] = useState(false);
  async function request(rate?: number | null) {
    if (locked.current) return;
    locked.current = true;
    setBusy(true);
    setMessage("");
    try {
      const response = await fetch(`/api/control/projects/${project}/destinations/${destination}/rate-limit`, {
        cache: "no-store", signal: AbortSignal.timeout(12000),
        ...(rate === undefined ? {} : {
          method: "POST", headers: {"Content-Type":"application/json"},
          body: JSON.stringify({requests_per_second:rate, revision:snapshot?.revision}),
        }),
      });
      const value = response.ok && readRate(await response.json(), project, destination);
      if (!value) {
        setSnapshot(null);
        setMessage(response.status === 409 ? "Settings changed. Refresh before editing." : "Rate settings unavailable. Refresh to check.");
        return;
      }
      setSnapshot(value);
      setInput(String(value.requests_per_second ?? ""));
    } catch {
      setSnapshot(null);
      setMessage("Unable to confirm settings. Refresh to check.");
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }
  return <details className="rounded-lg border border-zinc-800 p-3 text-xs"
    onToggle={event => { if (event.currentTarget.open) void request(); }}>
    <summary className="cursor-pointer font-medium">Destination rate limit</summary>
    <div className="mt-3 flex flex-wrap items-center gap-3">
      <span role="status">{busy ? "Checking…" : message || (snapshot &&
        (snapshot.requests_per_second === null ? "No additional cap" : snapshot.requests_per_second + " requests/s") +
        (snapshot.pending ? " · Awaiting sync" : " · Configured"))}</span>
      <button type="button" disabled={busy} className="underline" onClick={() => request()}>Refresh rate</button>
      {editable && snapshot && <>
        <label>Requests per second (1–200)
          <input className="ml-2 w-20 rounded border border-zinc-700 bg-transparent p-1" type="number"
            min={1} max={200} step={1} value={input} disabled={busy} onChange={e => setInput(e.target.value)} />
        </label>
        <button type="button" className="text-orange-400 disabled:opacity-50"
          disabled={busy || !/^\d+$/.test(input) || +input < 1 || +input > 200 || +input === snapshot.requests_per_second}
          onClick={() => request(+input)}>Save limit</button>
        {snapshot.requests_per_second !== null &&
          <button type="button" disabled={busy} onClick={() => request(null)}>Remove limit</button>}
      </>}
    </div>
    <p className="mt-2 text-zinc-400">Limits delivery starts after sync. Plan limits and receiver cooldowns still apply.</p>
  </details>;
}
