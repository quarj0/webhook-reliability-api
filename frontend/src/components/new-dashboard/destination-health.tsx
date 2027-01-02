"use client";
import { DashboardDate } from "../dashboard-date";

import { useState } from "react";
import type { destinationHealth } from "@/lib/destination-health";

export function DestinationHealth({ project, destination }: { project: string; destination: string }) {
  const [snapshot, setSnapshot] = useState<ReturnType<typeof destinationHealth>>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function refresh() {
    if (busy) return;
    setBusy(true);
    setSnapshot(null);
    setError("");
    try {
      const response = await fetch(
        "/api/dashboard/live?" + new URLSearchParams({ section: "destination-health", project, destination }),
        { cache: "no-store" },
      );
      if (response.status === 429) {
        setError("Too many requests. Try again in a minute.");
      } else if (!response.ok) {
        setError("Recovery health is unavailable for this destination.");
      } else {
        setSnapshot(await response.json());
      }
    } catch {
      setError("Could not load recovery health. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <details className="p-3 rounded-lg bg-[#09090b] border border-zinc-800/90 text-xs text-zinc-200"
      onToggle={event => {
        if (event.currentTarget.open && !snapshot && !busy) void refresh();
      }}>
      <summary className="cursor-pointer font-medium">Recovery health</summary>
      <div aria-live="polite" className="mt-2 space-y-2 text-zinc-400">
        {busy && <p>Loading recovery health…</p>}
        {error && <p>{error}</p>}
        {snapshot && (
          <dl className="grid gap-2 sm:grid-cols-2">
            {Object.entries({
              Destination: snapshot.status,
              Circuit: snapshot.circuit,
              Queued: snapshot.queued,
              "Consecutive failures": snapshot.failures ?? "—",
              "Dispatch concurrency": snapshot.concurrency ?? "—",
              "Receiver cooldown at observation": snapshot.cooldownSeconds
                ? `${snapshot.cooldownSeconds} s remaining` : "No active cooldown",
              ...Object.fromEntries(Object.entries(snapshot.times).map(([label, time]) =>
                [label, <DashboardDate key={label} value={time}/>])),
            }).map(([label, value]) => (
              <div key={label}>
                <dt className="text-[10px] font-mono uppercase text-zinc-500">{label}</dt>
                <dd className="font-mono text-zinc-200">{value}</dd>
              </div>
            ))}
          </dl>
        )}
        <button type="button" disabled={busy} onClick={refresh}
          className="rounded-lg border border-zinc-800 px-3 py-1.5 hover:text-zinc-100 disabled:opacity-50">
          Refresh health
        </button>
      </div>
    </details>
  );
}
