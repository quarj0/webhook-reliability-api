"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import type { DeliveryEvent, Usage } from "@/lib/types";

type OverviewSnapshot = {
  usage: Usage;
  events: DeliveryEvent[];
};

const POLL_INTERVAL_MS = 12_000;

export function DeliveryOverview({
  projectId,
  initialUsage,
  initialEvents,
  monthlyEventQuota,
  planCode,
}: {
  projectId: string;
  initialUsage: Usage;
  initialEvents: DeliveryEvent[];
  monthlyEventQuota: number | null;
  planCode?: string | null;
}) {
  const [snapshot, setSnapshot] = useState<OverviewSnapshot>({
    usage: initialUsage,
    events: initialEvents,
  });
  const [refreshFailed, setRefreshFailed] = useState(false);

  useEffect(() => {
    let active = true;
    let pending: AbortController | null = null;

    const refresh = async () => {
      if (!active || document.visibilityState !== "visible" || pending) return;
      const controller = new AbortController();
      pending = controller;
      try {
        const response = await fetch("/api/projects/" + projectId + "/overview", {
          cache: "no-store",
          credentials: "same-origin",
          signal: controller.signal,
        });
        if (!response.ok) throw new Error("Delivery overview unavailable");
        const result = (await response.json()) as OverviewSnapshot;
        if (!result?.usage?.current || !Array.isArray(result.events)) {
          throw new Error("Invalid delivery overview response");
        }
        if (active && !controller.signal.aborted) {
          setSnapshot({ usage: result.usage, events: result.events.slice(0, 6) });
          setRefreshFailed(false);
        }
      } catch {
        // Keep the last known good stats and activity when a refresh fails.
        if (active && !controller.signal.aborted) setRefreshFailed(true);
      } finally {
        if (pending === controller) pending = null;
      }
    };

    // Refresh any restored RSC snapshot immediately, then poll only while
    // visible. Browser focus also catches deliveries made in another tab.
    void refresh();
    const interval = window.setInterval(() => { void refresh(); }, POLL_INTERVAL_MS);
    const onVisibility = () => {
      if (document.visibilityState === "visible") void refresh();
    };
    window.addEventListener("focus", onVisibility);
    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      active = false;
      window.clearInterval(interval);
      window.removeEventListener("focus", onVisibility);
      document.removeEventListener("visibilitychange", onVisibility);
      pending?.abort();
    };
  }, [projectId]);

  const current = snapshot.usage.current;
  const total = Number(current.events_ingested ?? 0);
  const delivered = Number(current.events_delivered ?? 0);
  const failed = Number(current.events_failed ?? 0);
  const isFlex = (snapshot.usage.subscription?.plan_code ?? planCode) === "flex";
  const quota = typeof current.event_quota === "number"
    ? current.event_quota : monthlyEventQuota;
  const remaining = typeof current.events_remaining === "number"
    ? current.events_remaining
    : quota == null ? null : Math.max(quota - total, 0);
  const base = "/dashboard/projects/" + projectId;

  return (
    <>
      <section className="stats-row" aria-label="Delivery usage">
        <div>
          <span>EVENTS THIS MONTH</span>
          <strong>{total.toLocaleString()}</strong>
        </div>
        <div>
          <span>DELIVERED</span>
          <strong>{delivered.toLocaleString()}</strong>
        </div>
        <div>
          <span>FAILED</span>
          <strong>{failed.toLocaleString()}</strong>
        </div>
        <div>
          <span>{isFlex ? "BILLING MODEL" : "EVENTS REMAINING"}</span>
          <strong>
            {isFlex
              ? "Flex"
              : remaining === null ? "Unlimited" : Math.max(remaining, 0).toLocaleString()}
          </strong>
          {!isFlex && quota !== null && (
            <small className="workspace-muted">of {quota.toLocaleString()} monthly</small>
          )}
        </div>
      </section>
      <section id="activity" className="content-card activity-card">
        <div className="card-head">
          <div>
            <span className="kicker">DELIVERY LOG</span>
            <h2>Recent activity</h2>
            {refreshFailed && (
              <small role="status" className="workspace-muted">
                Live updates paused. Showing the latest available activity.
              </small>
            )}
          </div>
          <Link className="step-link" href={base + "/events"}>
            View all activity ↗
          </Link>
        </div>
        <div className="activity-list">
          {snapshot.events.map((event) => (
            <Link
              className="activity-row"
              key={event.id}
              href={base + "/events/" + event.id}
            >
              <span className={"activity-status status-" + event.status}>
                {event.status}
              </span>
              <div className="activity-title">
                <strong>{event.event_type}</strong>
                <small>{event.id}</small>
              </div>
              <span className="activity-date">
                {new Date(event.created_at).toLocaleString("en-GB", {
                  day: "numeric",
                  month: "short",
                  hour: "2-digit",
                  minute: "2-digit",
                  timeZone: "UTC",
                })}{" "}UTC
              </span>
              <span className="activity-arrow" aria-hidden="true">↗</span>
            </Link>
          ))}
          {snapshot.events.length === 0 && (
            <div className="empty-state">Your first event will appear here.</div>
          )}
        </div>
      </section>
    </>
  );
}
