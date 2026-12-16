"use client";

import { alertRowClass, DashboardAlertPanel } from "@/components/dashboard-alert-panels";

import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { parseMutedAlertPage, type MutedAlertIssuePage } from "@/lib/alert-issue";
import { boundedBackendRead } from "@/lib/bounded-backend-read";

export function MutedAlertIssues({ projectId, initial }: {
  projectId: string;
  initial: MutedAlertIssuePage;
}) {
  const router = useRouter();
  const [page, setPage] = useState(initial);
  const incomingKey = JSON.stringify(initial);
  const [initialKey, setInitialKey] = useState(incomingKey);
  if (incomingKey !== initialKey) {
    setInitialKey(incomingKey);
    setPage(initial);
  }
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const pending = useRef(false);
  const root = "/api/projects/" + projectId + "/alerts/issues/mutes";

  async function loadMore() {
    const before = page.next_before;
    if (pending.current || before === null) return;
    pending.current = true;
    setBusy(true);
    setStatus("");
    try {
      const result = await boundedBackendRead(
        signal => fetch(root + "?before=" + before, { signal, cache: "no-store" }),
        response => response.json(), 5000,
      );
      const next = parseMutedAlertPage(result?.data, before);
      if (!result?.ok || !next) {
        setStatus("Could not load more muted issues.");
        return;
      }
      setPage(previous => ({ results: [...previous.results, ...next.results], next_before: next.next_before }));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  async function resume(id: number) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setStatus("");
    try {
      const result = await boundedBackendRead(
        signal => fetch(root + "/" + id, { method: "DELETE", signal, cache: "no-store" }),
        async () => null, 5000,
      );
      if (result?.status !== 204) {
        setStatus("Could not confirm the change. Refresh the page before trying again.");
        router.refresh();
        return;
      }
      setPage(previous => ({ ...previous, results: previous.results.filter(item => item.id !== id) }));
      setStatus("Notifications resumed for this issue.");
      router.refresh();
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return (
    <DashboardAlertPanel title="Muted issues" description="Review ignored and snoozed delivery issues." busy={busy}>
        {!page.results.length && <p className="p-4 text-xs text-zinc-400">No ignored or snoozed issues.</p>}
        {page.results.length > 0 && <ul className="divide-y divide-zinc-800/70" aria-label="Muted issues">
          {page.results.map(item => (
            <li key={item.id} className={alertRowClass}>
              <div className="min-w-0">
                <strong className="break-words">{item.destination_name}</strong>
                <p className="text-zinc-400">
                  HTTP {item.http_status} · {item.snoozed_until ?
                    "Snoozed until " + new Date(item.snoozed_until).toISOString().slice(0, 16).replace("T", " ") + " UTC" :
                    "Ignored"}
                </p>
              </div>
              <button type="button" className="workspace-button workspace-button-alt" disabled={busy}
                aria-label={"Resume alerts for " + item.destination_name + ", HTTP " + item.http_status}
                onClick={() => void resume(item.id)}>Resume alerts</button>
            </li>
          ))}
        </ul>}
        {(page.next_before !== null || status) && <div className="p-4">
        {page.next_before !== null && <button type="button" className="workspace-button workspace-button-alt"
          disabled={busy} onClick={() => void loadMore()}>Load more</button>}
        {status && <p className="muted" role="status">{status}</p>}
        </div>}
    </DashboardAlertPanel>
  );
}
