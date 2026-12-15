"use client";

import Link from "next/link";
import {
  Activity,
  ChevronRight,
  CircleAlert,
  CircleCheck,
  Gauge,
  Inbox,
} from "lucide-react";
import { useEffect, useState } from "react";

import { readActivity } from "@/lib/activity-read";
import { WorkspaceAccountingNote } from "@/components/workspace-accounting-note";
import { parseWorkspaceAllowance } from "@/lib/workspace-allowance";
import { DeliveryTrendChart } from "@/components/delivery-trend";
import { DashboardMetrics, DashboardMonitoring } from "@/components/dashboard-frame";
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
  const [live, setLive] = useState(true);

  useEffect(() => {
    if (!live) return;
    let active = true;
    let pending: AbortController | null = null;

    const refresh = async () => {
      if (!active || document.visibilityState !== "visible" || pending) return;
      const controller = new AbortController();
      pending = controller;
      try {
        const result = await readActivity(
          "/api/projects/" + projectId + "/overview",
          (value) => {
            const data = value as OverviewSnapshot | null;
            return data?.usage?.current && Array.isArray(data.events)
              ? data
              : null;
          },
          controller.signal,
        );
        if (!result) throw new Error("Delivery overview unavailable");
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
  }, [projectId, initialRefreshFailed, live]);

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
    : invalidAllowance
      ? null
      : typeof current.event_quota === "number"
        ? current.event_quota
        : monthlyEventQuota;
  const remaining = invalidAllowance
    ? null
    : allowance
      ? isFlex
        ? allowance.flex_credits_remaining
        : allowance.events_remaining
      : (current.events_remaining ?? null);
  const base = "/dashboard/projects/" + projectId;
  return (
    <>
      <section className="hs-usage" aria-label="Delivery usage">
        <div className="hs-usage-heading">
          <h2 id="hs-usage-heading">Event usage</h2>
          <span>Project activity this month</span>
        </div>
        <DashboardMetrics>
          <div>
            <dt>
              <Activity size={15} aria-hidden="true" /> Accepted events
            </dt>
            <dd>
              {total.toLocaleString()}
              <small className="hs-usage-count-note">
                Includes API events and verified incoming webhooks, even when no
                route matches.
              </small>
            </dd>
          </div>
          <div>
            <dt>
              <CircleCheck size={15} aria-hidden="true" /> Delivered webhooks
            </dt>
            <dd>{delivered.toLocaleString()}</dd>
          </div>
          <div>
            <dt>
              <CircleAlert size={15} aria-hidden="true" /> Failed deliveries
            </dt>
            <dd>{failed.toLocaleString()}</dd>
          </div>
          <div className="hs-usage-allowance">
            <dt>
              <Gauge size={15} aria-hidden="true" />{" "}
              {isFlex ? "Workspace credits left" : "Workspace events left"}
            </dt>
            <dd>
              {remaining != null
                ? remaining.toLocaleString()
                : isFlex
                  ? "See billing"
                  : allowance && quota === null
                    ? "No event cap"
                    : "Unavailable"}
            </dd>
            <small className="workspace-muted">
              {isFlex
                ? "Prepaid workspace credits"
                : quota != null
                  ? `${quota.toLocaleString()} ${allowance?.workspace_monthly_events != null ? "workspace" : "configured"} events per ${prepaid ? "paid 30-day period" : "calendar month"}`
                  : "Event allowance"}
            </small>
          </div>
        </DashboardMetrics>
        <details className="hs-usage-details">
          <summary>How usage is counted</summary>
          <div>
            <p className="workspace-muted dashboard-usage-note">
              Project activity is shown separately from the shared workspace
              allowance. Automatic retries do not count as additional events.
              An accepted event may produce zero, one, or several deliveries.
              Delivery outcomes may include events accepted in an earlier month.
              {prepaid &&
                (allowance?.team_periods ?? []).map((period, index) => (
                  <span key={period.start + ":" + index}>
                    {" "}
                    Team period ends{" "}
                    {new Date(period.end).toLocaleString("en-GB", {
                      timeZone: "UTC",
                    })}{" "}
                    UTC; {period.used.toLocaleString()} units used.
                  </span>
                ))}
              {!prepaid && allowance?.workspace_monthly_events != null && (
                <>
                  {" "}
                  Monthly workspace units used:{" "}
                  {allowance.workspace_monthly_events.toLocaleString()}.
                </>
              )}
              {!isFlex && allowance?.flex_credits_remaining != null && (
                <>
                  {" "}
                  Flex credits available after plan units:{" "}
                  {allowance.flex_credits_remaining.toLocaleString()}.
                </>
              )}
            </p>
            <WorkspaceAccountingNote allowance={allowance} />
          </div>
        </details>
      </section>
      <DashboardMonitoring>
        <div className="hs-overview-primary">
          <section className="content-card hs-reference-chart" aria-label="Delivery throughput">
            <div className="card-head">
              <div>
                <h2>Delivery Throughput &amp; Outcomes</h2>
                <p className="workspace-muted">Last 24 hours across this project.</p>
              </div>
              <Link className="step-link" href={base + "/analytics"}>Analytics <ChevronRight size={14} aria-hidden="true" /></Link>
            </div>
            <DeliveryTrendChart trend={snapshot.metrics?.trend} variant="stacked" />
          </section>
          <DeliveryHealth metrics={snapshot.metrics ?? null} projectId={projectId} stale={refreshFailed} />
        </div>
        <div className="hs-reference-activity">
        <section id="activity" className="content-card activity-card">
          <div className="card-head">
            <div>
              <h2 className="hs-reference-stream-title">
                <span className="hs-live-dot" data-live={live && !refreshFailed} aria-hidden="true" /> Live Event Stream
              </h2>
              {refreshFailed && (
                <small role="status" className="workspace-muted">
                  Live updates paused. Showing the latest available activity.
                </small>
              )}
            </div>
            <button type="button" className="workspace-button workspace-button-alt hs-stream-toggle"
              aria-pressed={!live} onClick={() => setLive((currentLive) => !currentLive)}>
              {live ? "Pause" : "Resume"}
            </button>
          </div>
          <div className="activity-list">
            {snapshot.events.map((event) => (
              <Link
                className="activity-row"
                key={event.id}
                href={base + "/events/" + event.id}
              >
                <div className="activity-title">
                  <strong>{event.event_type}</strong>
                  {event.destination_name && <small>{event.destination_name}</small>}
                  <small>{event.id}</small>
                </div>
                <span className={"activity-status status-" + event.status}>
                  {event.status}
                </span>
                <time className="activity-date" dateTime={event.created_at}>
                  {new Date(event.created_at).toLocaleString("en-GB", {
                    day: "numeric",
                    month: "short",
                    hour: "2-digit",
                    minute: "2-digit",
                    timeZone: "UTC",
                  })}{" "}
                  UTC
                </time>
                <span className="activity-arrow" aria-hidden="true">
                  <ChevronRight size={16} />
                </span>
              </Link>
            ))}
            {snapshot.events.length === 0 && (
              <div className="empty-state hs-activity-empty">
                <Inbox size={21} aria-hidden="true" />
                <strong>
                  {refreshFailed
                    ? "Activity unavailable"
                    : "No recent deliveries"}
                </strong>
                <p>
                  {refreshFailed
                    ? "Check delivery logs or try again shortly."
                    : "Your first event will appear here."}
                </p>
              </div>
            )}
          </div>
          <div className="hs-reference-actions">
            <Link className="workspace-button workspace-button-alt" href={base + "/events"}>View delivery logs <ChevronRight size={14} aria-hidden="true" /></Link>
          </div>
        </section>
        </div>
      </DashboardMonitoring>
    </>
  );
}
