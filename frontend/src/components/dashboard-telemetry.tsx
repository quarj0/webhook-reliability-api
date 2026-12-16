import type { ReactNode } from "react";
import { DashboardMetrics } from "./dashboard-frame";

export const dashboardTelemetryLabels = [
  "Total Accepted (24h)", "Delivery Success Rate", "End-to-End Latency (p95)", "Pending / Failed",
] as const;

type Metric = { value: string; detail: string; annotation?: string };

export function DashboardTelemetryMetrics({ metrics }: { metrics: [Metric, Metric, Metric, Metric] }) {
  return <DashboardMetrics>
    {metrics.map((metric, index) => <div key={dashboardTelemetryLabels[index]}>
      <dt className="hs-telemetry-label">{dashboardTelemetryLabels[index]}
        {metric.annotation && <span>{metric.annotation}</span>}
      </dt>
      <dd>{metric.value}<small>{metric.detail}</small></dd>
    </div>)}
  </DashboardMetrics>;
}

export function DashboardTelemetryPanel({ title, description, actions, children, footer, id }: {
  title: string; description?: string; actions?: ReactNode; children: ReactNode;
  footer?: ReactNode; id?: string;
}) {
  return <section id={id} className="hs-telemetry-panel" aria-label={title}>
    <header><div><h2>{title}</h2>{description && <p>{description}</p>}</div>{actions}</header>
    {children}
    {footer && <footer>{footer}</footer>}
  </section>;
}

export type DashboardChartWindow = "24h" | "7d" | "30d";
const windows: DashboardChartWindow[] = ["24h", "7d", "30d"];

export function DashboardTimeRange({ current, onChange }: { current: DashboardChartWindow; onChange: (period: DashboardChartWindow) => void }) {
  return <div className="hs-telemetry-range" role="group" aria-label="Delivery chart time range">
    <button type="button" disabled title="Subhourly telemetry is unavailable">1h</button>
    {windows.map(period => <button key={period} type="button" aria-pressed={current === period} onClick={() => onChange(period)}>{period}</button>)}
  </div>;
}

export type DashboardOutcomeBucket = { label: string; delivered: number; pending: number; failed: number; detail?: string };

export function DashboardOutcomeChart({ buckets, pending = false }: { buckets?: DashboardOutcomeBucket[]; pending?: boolean }) {
  if (pending) return <p className="hs-telemetry-empty" role="status">Loading delivery trend…</p>;
  if (!buckets) return <p className="hs-telemetry-empty" role="status">Delivery trend is unavailable.</p>;
  const peak = Math.max(0, ...buckets.map(bucket => bucket.delivered + bucket.pending + bucket.failed));
  const series = ["delivered", "pending", "failed"] as const;
  return <>
    {peak > 0 ? <div className="hs-telemetry-bars" role="img" aria-label="Delivered, pending and failed events by acceptance time">
      {buckets.map((bucket, index) => <div key={index} className="hs-telemetry-bar-column">
        <div className="hs-telemetry-stack">
          {series.map(key => bucket[key] > 0 && <span key={key} title={`${bucket.detail ?? bucket.label} · ${key}: ${bucket[key].toLocaleString()}`}
            data-series={key} style={{ height: (bucket[key] / peak * 100) + "%" }} />)}
        </div>
        <span>{bucket.label}</span>
      </div>)}
    </div> : <p className="hs-telemetry-empty" role="status">No events were accepted in this window.</p>}
    <div className="hs-telemetry-legend">{series.map(key => <span key={key}><i data-series={key} aria-hidden="true" />{key}</span>)}</div>
    {peak > 0 && <details className="hs-telemetry-data">
      <summary>View trend as a table</summary>
      <table><caption className="sr-only">Delivery outcomes by acceptance time</caption>
        <thead><tr><th scope="col">Interval</th><th scope="col">Delivered</th><th scope="col">Pending</th><th scope="col">Failed</th></tr></thead>
        <tbody>{buckets.map((bucket, index) => <tr key={index}><th scope="row">{bucket.detail ?? bucket.label}</th>
          {series.map(key => <td key={key}>{bucket[key].toLocaleString()}</td>)}
        </tr>)}</tbody>
      </table>
    </details>}
  </>;
}

export function DashboardStreamLine({ event, time, destination, outcome, tone }: {
  event: string; time: ReactNode; destination?: string; outcome: ReactNode; tone?: "success" | "warning";
}) {
  return <>
    <span className="hs-telemetry-stream-line"><strong>{event}</strong><span>{time}</span></span>
    <span className="hs-telemetry-stream-line"><span>{destination ?? "—"}</span><span data-tone={tone}>{outcome}</span></span>
  </>;
}
