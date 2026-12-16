"use client";

import Link from "next/link";
import {
  Activity,
  CircleAlert,
  CircleCheck,
  Gauge,
} from "lucide-react";
import { useEffect, useState } from "react";

import { readActivity } from "@/lib/activity-read";
import { WorkspaceAccountingNote } from "@/components/workspace-accounting-note";
import { parseWorkspaceAllowance } from "@/lib/workspace-allowance";
import {
  DashboardOutcomeChart, DashboardStreamLine, DashboardTelemetryMetrics, DashboardTelemetryPanel, DashboardTimeRange,
  type DashboardChartWindow, type DashboardOutcomeBucket,
} from "@/components/dashboard-telemetry";
import { DashboardMetrics, DashboardMonitoring } from "@/components/dashboard-frame";
import { DeliveryInspector } from "@/components/delivery-inspector";
import { DeliveryHealth } from "@/components/delivery-health";
import type { DeliveryMetrics } from "@/lib/delivery-metrics";
import type { DeliveryEvent, Usage } from "@/lib/types";

type OverviewSnapshot = {
  usage: Usage;
  events: DeliveryEvent[];
  metrics?: DeliveryMetrics | null;
  chartMetrics?: DeliveryMetrics | null;
};

const POLL_INTERVAL_MS = 12_000;
const chartDays = { "24h": "1", "7d": "7", "30d": "30" } as const;
const utcTime = new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const utcDate = new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", day: "numeric", month: "short" });

function groupedTrend(trend: DeliveryMetrics["trend"]): DashboardOutcomeBucket[] | undefined {
  if (!trend) return undefined;
  const groupSize = Math.max(1, Math.ceil(trend.buckets.length / 7));
  const labels = trend.interval === "hour" ? utcTime : utcDate;
  const groups: DashboardOutcomeBucket[] = [];
  for (let i = 0; i < trend.buckets.length; i += groupSize) {
    const slice = trend.buckets.slice(i, i + groupSize);
    const start = labels.format(new Date(slice[0].start));
    const end = labels.format(new Date(slice[slice.length - 1].start));
    groups.push({
      label: start,
      detail: (start === end ? start : start + "–" + end) + " UTC",
      delivered: slice.reduce((sum, point) => sum + point.delivered, 0),
      pending: slice.reduce((sum, point) => sum + point.pending, 0),
      failed: slice.reduce((sum, point) => sum + point.failed, 0),
    });
  }
  return groups;
}

export function DeliveryOverview({
  projectId,
  initialUsage,
  initialEvents,
  initialMetrics = null,
  initialRefreshFailed = false,
  monthlyEventQuota,
  planCode,
  canTest = false,
}: {
  projectId: string;
  initialUsage: Usage;
  initialEvents: DeliveryEvent[];
  initialMetrics?: DeliveryMetrics | null;
  initialRefreshFailed?: boolean;
  monthlyEventQuota: number | null;
  planCode?: string | null;
  canTest?: boolean;
}) {
  const [snapshot, setSnapshot] = useState<OverviewSnapshot>({
    usage: initialUsage,
    events: initialEvents,
    metrics: initialMetrics,
    chartMetrics: initialMetrics,
  });
  const [refreshFailed, setRefreshFailed] = useState(initialRefreshFailed);
  const [live, setLive] = useState(true);
  const [inspectedEventId, setInspectedEventId] = useState<string | null>(null);
  const [chartRange, setChartRange] = useState<DashboardChartWindow>("24h");
  const [loadedRange, setLoadedRange] = useState<DashboardChartWindow>("24h");

  useEffect(() => {
    if (!live && loadedRange === chartRange) return;
    let active = true;
    let pending: AbortController | null = null;

    const refresh = async () => {
      if (!active || document.visibilityState !== "visible" || pending) return;
      const controller = new AbortController();
      pending = controller;
      try {
        const result = await readActivity(
          "/api/projects/" + projectId + "/overview" + (chartRange === "24h" ? "" : "?days=" + chartDays[chartRange]),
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
            chartMetrics: result.chartMetrics ?? (chartRange === "24h" ? result.metrics : null),
          });
          setLoadedRange(chartRange);
          setRefreshFailed(false);
        }
      } catch {
        // Keep the last known good stats and activity when a refresh fails.
        if (active) {
          setRefreshFailed(true);
          if (loadedRange !== chartRange) {
            // The previous chart is valid only for the range it came from.
            setSnapshot(previous => ({ ...previous, chartMetrics: null }));
            setLoadedRange(chartRange);
          }
        }
      } finally {
        if (pending === controller) pending = null;
      }
    };

    // A successful server snapshot already fetched these reads for this view.
    if (initialRefreshFailed || loadedRange !== chartRange) void refresh();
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
  }, [projectId, initialRefreshFailed, live, loadedRange, chartRange]);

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
  const eventMetrics = snapshot.metrics?.events;
  const trend = groupedTrend(snapshot.chartMetrics?.trend);
  return (
    <>
      <DashboardTelemetryMetrics metrics={[
        { value: eventMetrics ? eventMetrics.total.toLocaleString() : "—", detail: "Accepted by the webhook intake" },
        { value: eventMetrics?.terminal_success_rate != null ? eventMetrics.terminal_success_rate.toFixed(2) + "%" : "—", detail: "Share of completed events delivered" },
        { value: "—", detail: "End-to-end percentile not reported", annotation: "Unavailable" },
        { value: eventMetrics ? (eventMetrics.pending + eventMetrics.failed).toLocaleString() : "—", detail: "Pending or failed delivery outcomes" },
      ]} />
      <DashboardMonitoring>
        <DashboardTelemetryPanel title="Delivery Throughput & Outcomes"
          description="Delivery status by time accepted."
          actions={<DashboardTimeRange current={chartRange} onChange={setChartRange} />}
          footer={<Link href={base + "/events"}>Open Delivery Inspector</Link>}>
          <DashboardOutcomeChart buckets={trend} pending={loadedRange !== chartRange} />
        </DashboardTelemetryPanel>
        <DashboardTelemetryPanel id="activity" title="Live Event Stream"
          description={refreshFailed ? "Live updates paused. Showing the latest available activity." : undefined}
          actions={<button type="button" className="hs-telemetry-pause" aria-pressed={!live}
            onClick={() => setLive(value => !value)}>{live ? "Pause" : "Resume"}</button>}
          footer={<Link href={base + (canTest ? "/test-studio" : "/events")}>{canTest ? "Send Test Event" : "Open Delivery Inspector"}</Link>}>
          {snapshot.events.length ? <div className="hs-telemetry-stream">
            {snapshot.events.map(event => <Link key={event.id} href={base + "/events/" + event.id} prefetch={false}
              onClick={click => {
                if (click.button !== 0 || click.metaKey || click.ctrlKey || click.shiftKey || click.altKey) return;
                click.preventDefault();
                setInspectedEventId(event.id);
              }}>
              <DashboardStreamLine event={event.event_type}
                time={<time dateTime={event.created_at}>{utcTime.format(new Date(event.created_at))} UTC</time>}
                destination={event.destination_name} outcome={event.status}
                tone={event.status === "delivered" ? "success" : "warning"} />
            </Link>)}
          </div> : <p className="hs-telemetry-empty" role="status">{refreshFailed ? "Activity unavailable" : "No recent deliveries. Your first event will appear here."}</p>}
        </DashboardTelemetryPanel>
      </DashboardMonitoring>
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
      <DeliveryHealth metrics={snapshot.metrics ?? null} projectId={projectId} stale={refreshFailed} />
      {inspectedEventId && <DeliveryInspector key={inspectedEventId} projectId={projectId} eventId={inspectedEventId}
        canReplay={canTest} onReplayed={setInspectedEventId} onClose={() => setInspectedEventId(null)} />}
    </>
  );
}
