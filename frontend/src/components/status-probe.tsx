"use client";

import { useCallback, useEffect, useState } from "react";

type Status = "operational" | "degraded" | "unavailable";
type StatusResponse = { status: Status; checked_at: string };

const descriptions: Record<Status, string> = {
  operational: "API dependencies and the delivery worker are responding.",
  degraded: "At least one API dependency or delivery-worker check is unhealthy.",
  unavailable: "We cannot confirm the API's health at the moment.",
};

function validSnapshot(value: unknown): value is StatusResponse {
  if (!value || typeof value !== "object") return false;
  const data = value as Record<string, unknown>;
  return (data.status === "operational" ||
    data.status === "degraded" || data.status === "unavailable") &&
    typeof data.checked_at === "string" &&
    Number.isFinite(Date.parse(data.checked_at));
}

export function StatusProbe() {
  const [snapshot, setSnapshot] = useState<StatusResponse | null>(null);
  const [checking, setChecking] = useState(true);

  const check = useCallback(async (signal?: AbortSignal) => {
    setChecking(true);
    try {
      const response = await fetch("/api/public-status", {
        cache: "no-store", signal,
      });
      const payload: unknown = response.ok ? await response.json() : null;
      if (signal?.aborted) return;
      setSnapshot(validSnapshot(payload) ? payload : {
        status: "unavailable", checked_at: new Date().toISOString(),
      });
    } catch {
      if (signal?.aborted) return;
      setSnapshot({ status: "unavailable", checked_at: new Date().toISOString() });
    } finally {
      if (!signal?.aborted) setChecking(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void check(controller.signal);
    return () => controller.abort();
  }, [check]);

  const state = snapshot?.status;
  return (
    <section className="status-current" aria-label="Current operational status">
      <div className="status-current-heading">
        <div>
          <span className="eyebrow">CURRENT CHECK</span>
          <h2>API &amp; delivery pipeline</h2>
        </div>
        <button type="button" disabled={checking}
          onClick={() => void check()} className="status-refresh">
          {checking ? "Checking…" : "Check again"}
        </button>
      </div>
      <div className={"status-current-result" + (state ? " status-is-" + state : "")}
        aria-live="polite" role="status">
        <span className="status-current-indicator" aria-hidden="true" />
        <div>
          <strong>{!state ? "Checking service…" :
            state === "operational" ? "Operational" :
            state === "degraded" ? "Degraded" : "Status unavailable"}</strong>
          <p>{state ? descriptions[state] : "Requesting the latest health check."}</p>
        </div>
      </div>
      <p className="status-checked-at">
        {snapshot ? "Last checked " +
          new Date(snapshot.checked_at).toLocaleString("en-GB", {
            timeZone: "UTC", dateStyle: "medium", timeStyle: "short",
          }) + " UTC" : "No current result yet."}
      </p>
    </section>
  );
}
