"use client";

import { useCallback, useEffect, useRef, useState } from "react";

type Status = "operational" | "degraded" | "unavailable";
type StatusResponse = { status: Status; checked_at: string };

const REFRESH_MS = 30_000;

const descriptions: Record<Status, string> = {
  operational: "The latest service checks passed. Database health may use an earlier sample; see the check time below.",
  degraded: "One or more service checks are reporting a problem.",
  unavailable: "We cannot confirm service health at the moment.",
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
  const pageSignal = useRef<AbortSignal | null>(null);
  const activeSignal = useRef<AbortSignal | null>(null);

  const check = useCallback(async (signal: AbortSignal, automatic = false) => {
    if (signal.aborted || (activeSignal.current && !activeSignal.current.aborted)) return;
    activeSignal.current = signal;
    if (!automatic) setChecking(true);
    try {
      const response = await fetch("/api/public-status", {
        cache: "no-store", signal,
      });
      const payload: unknown = response.ok ? await response.json() : null;
      if (signal.aborted) return;
      setSnapshot(validSnapshot(payload) ? payload : {
        status: "unavailable", checked_at: new Date().toISOString(),
      });
    } catch {
      if (signal.aborted) return;
      setSnapshot({ status: "unavailable", checked_at: new Date().toISOString() });
    } finally {
      if (activeSignal.current === signal) activeSignal.current = null;
      if (!signal.aborted && !automatic) setChecking(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    pageSignal.current = controller.signal;
    const initialCheck = window.setTimeout(() => { void check(controller.signal); }, 0);

    const refreshIfActive = () => {
      if (document.visibilityState === "visible" && navigator.onLine) {
        void check(controller.signal, true);
      }
    };
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") refreshIfActive();
    };

    const interval = window.setInterval(refreshIfActive, REFRESH_MS);
    document.addEventListener("visibilitychange", onVisibilityChange);
    window.addEventListener("online", refreshIfActive);
    return () => {
      window.clearTimeout(initialCheck);
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.removeEventListener("online", refreshIfActive);
      controller.abort();
      if (pageSignal.current === controller.signal) pageSignal.current = null;
      if (activeSignal.current === controller.signal) activeSignal.current = null;
    };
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
          onClick={() => { if (pageSignal.current) void check(pageSignal.current); }}
          className="status-refresh">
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
