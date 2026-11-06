"use client";

import { useCallback, useEffect, useState } from "react";
import toast from "react-hot-toast";

type Report = {
  incoming: { total: number; active: number; inactive: number; without_active_routing: number };
  destinations: { active: number; inactive: number };
  recent_deliveries: Array<{
    event_id: string; status: string; attempts: number;
    last_http_status: number | null; last_duration_ms: number | null;
    created_at: string;
  }>;
  suggestions: string[];
};

export function SupportDiagnostics({
  projectId, onBack,
}: { projectId: string; onBack: () => void }) {
  const [report, setReport] = useState<Report | null>(null);
  const [busy, setBusy] = useState(true);
  const refresh = useCallback(async () => {
    setBusy(true);
    try {
      const response = await fetch(
        "/api/support/diagnostics?project_id=" + encodeURIComponent(projectId),
        { cache: "no-store" },
      );
      const result = await response.json() as Report & { detail?: string };
      if (!response.ok) throw new Error(result.detail || "Unable to run diagnostics.");
      setReport(result);
    } catch (error) {
      toast.error((error as Error).message);
    } finally {
      setBusy(false);
    }
  }, [projectId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const base = "/dashboard/projects/" + projectId;
  return (
    <div className="hs-support-workspace">
      <button type="button" className="hs-support-back" onClick={onBack}>← Back to chat</button>
      <h3>Project diagnostics</h3>
      <p>Read-only checks from your project's incoming connections and delivery records.</p>
      <button type="button" disabled={busy} onClick={() => void refresh()}>
        {busy ? "Checking…" : "Refresh diagnostics"}
      </button>
      {report && (
        <>
          <dl className="hs-support-diagnostics">
            <div><dt>Incoming connections</dt>
              <dd>{report.incoming.active} active · {report.incoming.inactive} inactive</dd></div>
            <div><dt>Missing active routes</dt>
              <dd>{report.incoming.without_active_routing}</dd></div>
            <div><dt>Destinations</dt>
              <dd>{report.destinations.active} active · {report.destinations.inactive} inactive</dd></div>
          </dl>
          <h4>Recent deliveries</h4>
          {report.recent_deliveries.length === 0 ? <p>No recent deliveries found.</p> :
            <ul className="hs-support-source-list">
              {report.recent_deliveries.map((event) => (
                <li key={event.event_id}>
                  <div><strong>{event.status}</strong>
                    <small>Attempts: {event.attempts} ·
                      HTTP {event.last_http_status ?? "—"} ·
                      {event.last_duration_ms ?? "—"} ms</small></div>
                  <a href={base + "/events/" + encodeURIComponent(event.event_id)}>
                    View event
                  </a>
                </li>
              ))}
            </ul>
          }
          {report.suggestions.length > 0 && (
            <>
              <h4>What to check</h4>
              <ul className="hs-support-diagnostic-hints">
                {report.suggestions.map((tip) => <li key={tip}>{tip}</li>)}
              </ul>
            </>
          )}
          <p className="hs-support-private-note">
            Request bodies, headers, credentials and raw server logs are not accessed.
          </p>
          <div className="hs-support-inline-actions">
            <a href={base + "/incoming"}>Manage incoming connections</a>
            <a href={base + "/events"}>View activity</a>
          </div>
        </>
      )}
    </div>
  );
}
