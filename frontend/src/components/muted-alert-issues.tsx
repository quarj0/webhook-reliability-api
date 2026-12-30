"use client";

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
  const [resuming, setResuming] = useState<ReadonlySet<number>>(() => new Set());
  const [loadingMore, setLoadingMore] = useState(false);
  const [status, setStatus] = useState("");
  const loadingMoreLock = useRef(false);
  const resumingLock = useRef(new Set<number>());
  const root = "/api/projects/" + projectId + "/alerts/issues/mutes";

  async function loadMore() {
    const before = page.next_before;
    if (loadingMoreLock.current || before === null) return;
    loadingMoreLock.current = true;
    setLoadingMore(true);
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
      loadingMoreLock.current = false;
      setLoadingMore(false);
    }
  }

  async function resume(id: number) {
    if (resumingLock.current.has(id)) return;
    resumingLock.current.add(id);
    setResuming(new Set(resumingLock.current));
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
      resumingLock.current.delete(id);
      setResuming(new Set(resumingLock.current));
    }
  }

  return (
    <section className="integration-card" aria-label="Muted issues" aria-busy={loadingMore || resuming.size > 0}>
      <div className="hs-alert-section">
        <h2>Muted issues</h2>
        {!page.results.length && <p className="muted">No ignored or snoozed issues.</p>}
        {page.results.length > 0 && <ul className="my-2 space-y-3">
          {page.results.map(item => (
            <li key={item.id} className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0">
                <strong className="break-words">{item.destination_name}</strong>
                <p className="muted">
                  HTTP {item.http_status} · {item.snoozed_until ?
                    "Snoozed until " + new Date(item.snoozed_until).toISOString().slice(0, 16).replace("T", " ") + " UTC" :
                    "Ignored"}
                </p>
              </div>
              <button type="button" className="workspace-button workspace-button-alt" disabled={resuming.has(item.id)}
                aria-label={"Resume alerts for " + item.destination_name + ", HTTP " + item.http_status}
                onClick={() => void resume(item.id)}>Resume alerts</button>
            </li>
          ))}
        </ul>}
        {page.next_before !== null && <button type="button" className="workspace-button workspace-button-alt"
          disabled={loadingMore} onClick={() => void loadMore()}>Load more</button>}
        {status && <p className="muted" role="status">{status}</p>}
      </div>
    </section>
  );
}
