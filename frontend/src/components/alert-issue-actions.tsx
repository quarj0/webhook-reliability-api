"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { issueActionConfirmed, parseAlertIssue, type AlertIssue, type IssueAction } from "@/lib/alert-issue";
import { boundedBackendRead } from "@/lib/bounded-backend-read";

const confirmations: Record<IssueAction, string> = {
  ignore: "Repeat notifications for this issue are off.",
  snooze_1h: "This issue is snoozed for 1 hour.",
  snooze_24h: "This issue is snoozed for 24 hours.",
  unmute: "Notifications for this issue are back on.",
};

export function AlertIssueActions({ projectId, notificationId, initial }: {
  projectId: string;
  notificationId: string;
  initial: AlertIssue | null;
}) {
  const router = useRouter();
  const [issue, setIssue] = useState(initial);
  const incomingKey = initial ? [initial.state, initial.snoozed_until].join(":") : null;
  const [initialKey, setInitialKey] = useState(incomingKey);
  if (incomingKey !== initialKey) {
    setInitialKey(incomingKey);
    setIssue(initial);
  }
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const pending = useRef(false);
  const root = "/api/projects/" + projectId + "/alerts/issues/" + notificationId;

  async function update(action?: IssueAction) {
    if (pending.current || (action && !issue)) return;
    pending.current = true;
    setBusy(true);
    setNotice("");
    try {
      const result = await boundedBackendRead(
        signal => fetch(root, {
          signal, cache: "no-store", ...(action ? {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action }),
          } : {}),
        }), response => response.json(), 6000,
      );
      const next = parseAlertIssue(result?.data, notificationId);
      if (!result?.ok || !next || (action && !issueActionConfirmed(next, action))) {
        setIssue(null);
        setNotice(action ? "Change not confirmed. Refresh to check the saved state." : "Could not load this alert.");
        return;
      }
      setIssue(next);
      setNotice(action ? confirmations[action] : "Alert status refreshed.");
      if (action) router.refresh();
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return (
    <section className="integration-card" aria-labelledby="alert-issue-heading" aria-busy={busy}>
      <div className="integration-head">
        <h2 id="alert-issue-heading">Alert actions</h2>
        {issue && <span className="pill">{{ active: "Active", ignored: "Ignored", snoozed: "Snoozed" }[issue.state]}</span>}
      </div>
      {issue ? <>
        <p><strong>HTTP {issue.http_status}</strong> on this destination. Actions affect alerts with this same status and destination, not deliveries or retries.</p>
        {issue.snoozed_until && <p className="muted">
          Snoozed until {new Date(issue.snoozed_until).toISOString().slice(0, 16).replace("T", " ")} UTC.
        </p>}
        <div className="workspace-actions flex flex-wrap items-center gap-2">
          {issue.state === "active" ? <>
            <button type="button" className="workspace-button" disabled={busy} onClick={() => void update("ignore")}>Ignore repeat alerts</button>
            <button type="button" className="workspace-button workspace-button-alt" disabled={busy} onClick={() => void update("snooze_1h")}>Snooze for 1 hour</button>
            <button type="button" className="workspace-button workspace-button-alt" disabled={busy} onClick={() => void update("snooze_24h")}>Snooze for 24 hours</button>
          </> : <button type="button" className="workspace-button" disabled={busy} onClick={() => void update("unmute")}>Resume alerts</button>}
          <Link className="workspace-back" href={"/dashboard/projects/" + projectId + "/events/" + issue.event_id}>View event</Link>
        </div>
      </> : <>
        {!notice && <p className="muted">This alert is unavailable or does not support actions.</p>}
        <button type="button" className="workspace-button workspace-button-alt" disabled={busy} onClick={() => void update()}>
          {busy ? "Refreshing…" : "Refresh alert"}
        </button>
      </>}
      {notice && <p className="muted" role="status">{notice}</p>}
    </section>
  );
}
