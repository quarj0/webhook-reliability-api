import Link from "next/link";
import type { ReactNode } from "react";
import {
  DashboardOutcomeChart, DashboardTelemetryPanel, type DashboardChartWindow, type DashboardOutcomeBucket,
} from "./dashboard-telemetry";
import type { DeliveryTrend } from "@/lib/delivery-metrics";

const ranges = [
  ["24h", "1 day", "1"], ["7d", "7 days", "7"], ["30d", "30 days", "30"],
] as const;
const rangeStyle = "rounded px-2 py-1 font-mono text-[11px] leading-normal text-[var(--console-muted)] hover:bg-[var(--console-panel)] disabled:opacity-45";
const selectedStyle = " bg-[var(--console-accent-solid)] text-white hover:bg-[var(--console-accent-solid)]";
const utcTime = new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const utcDate = new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", day: "numeric", month: "short" });

export function dashboardAnalyticsBuckets(trend: DeliveryTrend | undefined): DashboardOutcomeBucket[] | undefined {
  if (!trend) return undefined;
  const groupSize = Math.max(1, Math.ceil(trend.buckets.length / 7));
  const labels = trend.interval === "hour" ? utcTime : utcDate;
  const result: DashboardOutcomeBucket[] = [];
  for (let i = 0; i < trend.buckets.length; i += groupSize) {
    const group = trend.buckets.slice(i, i + groupSize);
    const start = labels.format(new Date(group[0].start));
    const end = labels.format(new Date(group[group.length - 1].start));
    result.push({
      label: start,
      detail: (start === end ? start : start + "–" + end) + " UTC",
      delivered: group.reduce((sum, val) => sum + val.delivered, 0),
      pending: group.reduce((sum, val) => sum + val.pending, 0),
      failed: group.reduce((sum, val) => sum + val.failed, 0),
    });
  }
  return result;
}

type Totals = { delivered: number; pending: number; failed: number };

export function DashboardAnalytics({
  buckets, totals, range, onChange, rangeBase, canUseExtendedWindow = true, onInspect, inspectorHref,
  description, timing, supplemental,
}: {
  buckets?: DashboardOutcomeBucket[]; totals: Totals | null; range: DashboardChartWindow;
  onChange?: (value: DashboardChartWindow) => void; rangeBase?: string; canUseExtendedWindow?: boolean;
  onInspect?: () => void; inspectorHref?: string; description: string; timing?: ReactNode; supplemental?: ReactNode;
}) {
  return <section className="space-y-4" aria-label="Delivery Analytics">
    <DashboardTelemetryPanel title="Delivery Throughput & Outcomes" description={description}
      actions={<nav aria-label="Reporting window" className="flex flex-wrap gap-1 rounded-lg border border-[var(--console-border)] bg-[var(--console-canvas)] p-[3px]">
        <button type="button" disabled title="Subhourly telemetry is unavailable" className={rangeStyle}>1h</button>
        {ranges.map(([period, label, days]) => {
          const selected = range === period;
          const disabled = period === "30d" && !canUseExtendedWindow;
          const className = rangeStyle + (selected ? selectedStyle : "");
          return rangeBase && !disabled
            ? <Link key={period} href={rangeBase + "?days=" + days} aria-label={label}
                aria-current={selected ? "page" : undefined} className={className}>{period}</Link>
            : <button key={period} type="button" disabled={disabled} aria-label={label}
                aria-pressed={selected} onClick={() => onChange?.(period)} className={className}
                title={disabled ? "Team includes 30-day analytics" : undefined}>{period}</button>;
        })}
      </nav>}
      footer={inspectorHref
        ? <Link href={inspectorHref}>Open Delivery Inspector</Link>
        : <button type="button" onClick={onInspect}>Open Delivery Inspector</button>}>
      <DashboardOutcomeChart buckets={buckets} />
    </DashboardTelemetryPanel>
    <section className="hs-reference-settings-card">
      <h2>Delivery totals</h2>
      {totals ? <dl className="grid grid-cols-3 gap-3 text-xs">
        {(["delivered", "pending", "failed"] as const).map(name => (
          <div key={name}><dt className="capitalize">{name}</dt><dd>{totals[name].toLocaleString()}</dd></div>
        ))}
      </dl> : <p role="status">Delivery totals are temporarily unavailable for this window.</p>}
    </section>
    {supplemental}
    {timing ?? <section className="hs-reference-settings-card">
      <h2>Delivery timing</h2>
      <p>Network timing stages are unavailable in Test Mode because no network calls are made.</p>
    </section>}
  </section>;
}
