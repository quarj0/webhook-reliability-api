"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { WorkspaceAccountingNote } from "@/components/workspace-accounting-note";
import { parseWorkspaceAllowance } from "@/lib/workspace-allowance";
import { DeliveryHealth } from "@/components/delivery-health";
import type { DeliveryMetrics } from "@/lib/delivery-metrics";
import type { DeliveryEvent, Usage } from "@/lib/types";

type OverviewSnapshot = {
  usage: Usage;
  events: DeliveryEvent[];
  metrics?: DeliveryMetrics | null;
};

const POLL_INTERVAL_MS = 12_000;

export function DeliveryOverview({
  projectId,
  initialUsage,
  initialEvents,
  initialMetrics = null,
  initialRefreshFailed = false,
  monthlyEventQuota,
  planCode,
}: {
  projectId: string;
  initialUsage: Usage;
  initialEvents: DeliveryEvent[];
  initialMetrics?: DeliveryMetrics | null;
  initialRefreshFailed?: boolean;
  monthlyEventQuota: number | null;
  planCode?: string | null;
}) {
  const [snapshot, setSnapshot] = useState<OverviewSnapshot>({
    usage: initialUsage,
    events: initialEvents,
    metrics: initialMetrics,
  });
  const [refreshFailed, setRefreshFailed] = useState(initialRefreshFailed);

  useEffect(() => {
    let active = true;
    let pending: AbortController | null = null;

    const refresh = async () => {
      if (!active || document.visibilityState !== "visible" || pending) return;
      const controller = new AbortController();
      pending = controller;
      const timeout = window.setTimeout(() => controller.abort(), 8000);
      try {
        const response = await fetch(
          "/api/projects/" + projectId + "/overview",
          {
            cache: "no-store",
            credentials: "same-origin",
            signal: controller.signal,
          },
        );
        if (!response.ok) throw new Error("Delivery overview unavailable");
        const result = (await response.json()) as OverviewSnapshot;
        if (!result?.usage?.current || !Array.isArray(result.events)) {
          throw new Error("Invalid delivery overview response");
        }
        if (active && !controller.signal.aborted) {
          setSnapshot({
            usage: result.usage,
            events: result.events.slice(0, 6),
            metrics: result.metrics ?? null,
          });
          setRefreshFailed(false);
        }
      } catch {
        // Keep the last known good stats and activity when a refresh fails.
        if (active) setRefreshFailed(true);
      } finally {
        window.clearTimeout(timeout);
        if (pending === controller) pending = null;
      }
    };

    // A successful server snapshot already fetched these reads for this view.
    if (initialRefreshFailed) void refresh();
    const interval = window.setInterval(() => {
      void refresh();
    }, POLL_INTERVAL_MS);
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
  }, [projectId, initialRefreshFailed]);

  const current = snapshot.usage.current;
  const total = Number(current.events_ingested ?? 0);
  const delivered = Number(current.events_delivered ?? 0);
  const failed = Number(current.events_failed ?? 0);
  const allowance = parseWorkspaceAllowance(snapshot.usage.allowance);
  const invalidAllowance = snapshot.usage.allowance !== undefined && !allowance;
  const prepaid = allowance?.allowance_window === "prepaid_period";
  const isFlex = allowance
    ? allowance.allowance_type === "credits"
    : (snapshot.usage.subscription?.plan_code ?? planCode) === "flex";
  const quota = allowance
    ? allowance.event_quota
    : invalidAllowance ? null : typeof current.event_quota === "number"
      ? current.event_quota
      : monthlyEventQuota;
  const remaining = invalidAllowance ? null : allowance
    ? isFlex
      ? allowance.flex_credits_remaining
      : allowance.events_remaining
    : current.events_remaining ?? null;
  const base = "/dashboard/projects/" + projectId;
  const compactMetric = {
    background: "transparent",
    border: "none",
    borderRadius: 0,
    boxShadow: "none",
    padding: "5px 0",
    minWidth: 0,
  } as const;
  const compactValue = {
    fontSize: "clamp(22px, 2.8vw, 27px)",
    marginTop: 5,
  } as const;

  return (
    <>
      <section
        className="stats-row"
        aria-label="Delivery usage"
        style={{ margin: "12px 0 18px", gap: "12px 20px" }}
      >
        <div style={compactMetric}>
          <span>PROJECT EVENTS THIS MONTH</span>
          <strong style={compactValue}>{total.toLocaleString()}</strong>
        </div>
        <div style={compactMetric}>
          <span>DELIVERED</span>
          <strong style={compactValue}>{delivered.toLocaleString()}</strong>
        </div>
        <div style={compactMetric}>
          <span>FAILED</span>
          <strong style={compactValue}>{failed.toLocaleString()}</strong>
        </div>
        <div style={compactMetric}>
          <span>{isFlex ? "CREDITS REMAINING" : "EVENTS REMAINING"}</span>
          <strong style={compactValue}>
            {remaining != null
              ? remaining.toLocaleString()
              : isFlex
                ? "See billing"
                : allowance && quota === null ? "No event cap" : "Unavailable"}
          </strong>
          <small
            className="workspace-muted"
            style={{ display: "block", fontSize: 11, marginTop: 3 }}
          >
            {isFlex
              ? "Prepaid workspace credits"
              : quota != null
                ? `${quota.toLocaleString()} ${allowance?.workspace_monthly_events != null ? "workspace" : "configured"} event units per ${prepaid ? "paid 30-day period" : "calendar month"}`
                : "Accepted-event allowance"}
          </small>
        </div>
      </section>
      <p className="workspace-muted dashboard-usage-note">
        Project activity is shown separately from the shared workspace allowance.
        Automatic retries do not consume additional units. Delivery outcomes may
        include events accepted in an earlier month.
        {prepaid && (allowance?.team_periods ?? []).map((period, index) => (
          <span key={period.start + ":" + index}> Team period ends {new Date(period.end).toLocaleString("en-GB", { timeZone: "UTC" })} UTC; {period.used.toLocaleString()} units used.</span>
        ))}
        {!prepaid && allowance?.workspace_monthly_events != null && (
          <> Monthly workspace units used: {allowance.workspace_monthly_events.toLocaleString()}.</>
        )}
        {!isFlex && allowance?.flex_credits_remaining != null && (
          <> Flex credits available after plan units: {allowance.flex_credits_remaining.toLocaleString()}.</>
        )}
      </p>
      <WorkspaceAccountingNote allowance={allowance} />
      <DeliveryHealth
        metrics={snapshot.metrics ?? null}
        projectId={projectId}
        stale={refreshFailed}
      />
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
            View delivery logs ↗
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
                })}{" "}
                UTC
              </span>
              <span className="activity-arrow" aria-hidden="true">
                ↗
              </span>
            </Link>
          ))}
          {snapshot.events.length === 0 && (
            <div className="empty-state">
              {refreshFailed
                ? "Recent activity is unavailable. Open delivery logs or try again shortly."
                : "Your first event will appear here."}
            </div>
          )}
        </div>
      </section>
    </>
  );
}
