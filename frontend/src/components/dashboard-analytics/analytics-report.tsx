'use client';

import { useId, useState, type ReactNode } from 'react';
import { failureKinds, type AnalyticsResource, type AnalyticsSnapshot, type Latency, type Metrics } from '@/lib/advanced-analytics';

const card = 'rounded-xl bg-[#111113] border border-zinc-800 p-4 sm:p-5 min-w-0';
const th = 'p-2.5 text-left font-medium whitespace-nowrap text-zinc-400';
const td = 'p-2.5 text-zinc-200 font-mono whitespace-nowrap';
const completionColor = { first: 'bg-indigo-500', retry: 'bg-amber-500' };
const numeric = (n: number) => n.toLocaleString();
const ms = (value: number | null) => value === null ? '—' : `${value.toLocaleString(undefined, { maximumFractionDigits: 2 })} ms`;
const instant = (value: string) => new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short', timeZone: 'UTC' }).format(new Date(value)) + ' UTC';
const rate = (metrics: Metrics) => {
  const terminal = metrics.events.delivered + metrics.events.failed;
  return terminal ? `${(100 * metrics.events.delivered / terminal).toFixed(2)}%` : '—';
};

function TableRegion({ label, children }: { label: string; children: ReactNode }) {
  return <div role="region" aria-label={label} tabIndex={0} className="overflow-x-auto max-w-full rounded-md border border-zinc-800">
    <table aria-label={label} className="w-full border-collapse text-xs">{children}</table>
  </div>;
}

function LatencyTable({ metrics, label }: { metrics: Metrics; label: string }) {
  const stages: [string, Latency][] = [
    ['End-to-end delivery', metrics.latency.end_to_end_ms],
    ['Dispatch duration', metrics.latency.dispatch_ms],
    ['Receiver response', metrics.latency.receiver_ms],
  ];
  return <TableRegion label={label}>
    <thead className="bg-[#09090b]"><tr>{['Measurement', 'Samples', 'p50', 'p95', 'p99'].map(title => <th key={title} scope="col" className={th}>{title}</th>)}</tr></thead>
    <tbody className="divide-y divide-zinc-800">{stages.map(([name, row]) => <tr key={name}>
      <th scope="row" className={th}>{name}</th><td className={td}>{numeric(row.samples)}</td><td className={td}>{ms(row.p50)}</td><td className={td}>{ms(row.p95)}</td><td className={td}>{ms(row.p99)}</td>
    </tr>)}</tbody>
  </TableRegion>;
}

function OutcomeTables({ metrics, heading }: { metrics: Metrics; heading: string }) {
  return <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
    <section className="min-w-0 space-y-2">
      <h3 className="text-sm font-semibold text-zinc-100">HTTP status codes</h3>
      <p className="text-xs text-zinc-400">{numeric(metrics.attempts.with_http_status)} of {numeric(metrics.attempts.total)} attempts have a recorded HTTP response.</p>
      {metrics.http_status.length ? <TableRegion label={`${heading} HTTP status codes`}>
        <thead className="bg-[#09090b]"><tr><th scope="col" className={th}>HTTP status</th><th scope="col" className={th}>Attempts</th></tr></thead>
        <tbody className="divide-y divide-zinc-800">{metrics.http_status.map(row => <tr key={row.status}><th scope="row" className={th}>{row.status}</th><td className={td}>{numeric(row.count)}</td></tr>)}</tbody>
      </TableRegion> : <p className="text-sm text-zinc-400">No recorded HTTP status codes.</p>}
    </section>
    <section className="min-w-0 space-y-2">
      <h3 className="text-sm font-semibold text-zinc-100">Failure breakdown</h3>
      <p className="text-xs text-zinc-400">Recorded unsuccessful attempt classifications. Counts are attempts, not unique failed events.</p>
      {metrics.failures.length ? <TableRegion label={`${heading} failure breakdown`}>
        <thead className="bg-[#09090b]"><tr><th scope="col" className={th}>Classification</th><th scope="col" className={th}>Attempts</th></tr></thead>
        <tbody className="divide-y divide-zinc-800">{metrics.failures.map(row => <tr key={row.kind}><th scope="row" className={th}>{failureKinds[row.kind]}</th><td className={td}>{numeric(row.count)}</td></tr>)}</tbody>
      </TableRegion> : <p className="text-sm text-zinc-400">No recorded failure classifications.</p>}
    </section>
  </div>;
}

function ResourceTable({ rows, groups, kind, unattributed }: {
  rows: AnalyticsResource[]; groups: number; kind: 'destination' | 'source'; unattributed?: number;
}) {
  const label = kind === 'destination' ? 'Destination' : 'Source';
  const [selected, setSelected] = useState('');
  const heading = useId(), details = rows.find(row => row.id === selected);
  return <section className={`${card} space-y-4`} aria-labelledby={heading}>
    <div>
      <h2 id={heading} className="text-sm font-semibold text-zinc-100">Per-{kind} performance</h2>
      <p className="text-xs text-zinc-400 mt-1">{numeric(rows.length)} of {numeric(groups)} {kind} groups, ordered by accepted events. {groups > rows.length ? 'Only the top 100 groups are shown.' : 'All retained groups are shown.'}</p>
      {unattributed !== undefined && <p className="text-xs text-zinc-400 mt-1">{numeric(unattributed)} accepted events have no verified source attribution (including direct outbound submissions).</p>}
      {rows.length > 0 && <p className="text-xs text-zinc-400 mt-1">Historical resources are identified by their recorded IDs.</p>}
    </div>
    {rows.length === 0 ? <p className="text-sm text-zinc-400">No retained {kind} performance records.</p> :
      <TableRegion label={`${label} performance`}>
        <thead className="bg-[#09090b]"><tr>{[`${label} ID`, 'Accepted', 'Delivered', 'Failed', 'Success rate', 'Retries', 'End-to-end p50', 'End-to-end p95', 'End-to-end p99', 'Samples', 'Details'].map(title => <th scope="col" key={title} className={th}>{title}</th>)}</tr></thead>
        <tbody className="divide-y divide-zinc-800">{rows.map(row => <tr key={row.id}>
          <th scope="row" className={`${th} font-mono text-zinc-200`}>{row.id}</th>
          <td className={td}>{numeric(row.events.accepted)}</td><td className={td}>{numeric(row.events.delivered)}</td><td className={td}>{numeric(row.events.failed)}</td>
          <td className={td}>{rate(row)}</td><td className={td}>{numeric(row.attempts.retried)}</td>
          <td className={td}>{ms(row.latency.end_to_end_ms.p50)}</td><td className={td}>{ms(row.latency.end_to_end_ms.p95)}</td><td className={td}>{ms(row.latency.end_to_end_ms.p99)}</td>
          <td className={td}>{numeric(row.latency.end_to_end_ms.samples)}</td>
          <td className={td}><button type="button" aria-expanded={selected === row.id} aria-label={`Inspect ${kind} ${row.id}`} onClick={() => setSelected(s => s === row.id ? '' : row.id)} className="text-indigo-400 hover:underline">{selected === row.id ? 'Close' : 'Inspect'}</button></td>
        </tr>)}</tbody>
      </TableRegion>}
    {details && <div className="rounded-lg border border-zinc-800 bg-[#09090b] p-3 space-y-4">
      <h3 className="text-sm font-semibold text-zinc-100">{label} {details.id}</h3>
      <LatencyTable metrics={details} label={`${label} latency distribution`} />
      <OutcomeTables metrics={details} heading={label} />
    </div>}
  </section>;
}

function PeriodComparison({ snapshot }: { snapshot: AnalyticsSnapshot }) {
  const measures: [string, (metrics: Metrics) => string][] = [
    ['Accepted HTTP events', m => numeric(m.events.accepted)], ['Delivered', m => numeric(m.events.delivered)],
    ['Failed', m => numeric(m.events.failed)], ['Pending / delivering', m => numeric(m.events.pending)],
    ['Terminal success rate', rate], ['Recorded attempts', m => numeric(m.attempts.total)],
    ['Retry attempts', m => numeric(m.attempts.retried)], ['Recovered after retry', m => numeric(m.events.recovered_after_retry)],
    ['End-to-end p50', m => ms(m.latency.end_to_end_ms.p50)], ['End-to-end p95', m => ms(m.latency.end_to_end_ms.p95)],
    ['End-to-end p99', m => ms(m.latency.end_to_end_ms.p99)], ['End-to-end samples', m => numeric(m.latency.end_to_end_ms.samples)],
  ];
  const { current, previous } = snapshot;
  return <section className={`${card} space-y-3`} aria-labelledby="period-comparison-heading">
    <h2 id="period-comparison-heading" className="text-sm font-semibold text-zinc-100">Period comparison</h2>
    <p className="text-xs text-zinc-400">Current cohort: {instant(current.start)} to {instant(current.end)}.</p>
    {previous ? <p className="text-xs text-zinc-400">Previous cohort: {instant(previous.start)} to {instant(previous.end)}. Both cohorts show recorded outcomes as of capture, not historical point-in-time states.</p> :
      <p className="text-xs text-zinc-400">The previous full time range is outside the retained history. Comparison is unavailable.</p>}
    <TableRegion label="Current and previous period comparison">
      <thead className="bg-[#09090b]"><tr><th scope="col" className={th}>Measurement</th><th scope="col" className={th}>Current</th><th scope="col" className={th}>Previous</th></tr></thead>
      <tbody className="divide-y divide-zinc-800">{measures.map(([name, format]) => <tr key={name}>
        <th scope="row" className={th}>{name}</th><td className={td}>{format(current)}</td><td className={td}>{previous ? format(previous) : '—'}</td>
      </tr>)}</tbody>
    </TableRegion>
    {previous && <><h3 className="text-sm font-semibold text-zinc-100">Previous latency distribution</h3><LatencyTable metrics={previous} label="Previous latency distribution" /></>}
  </section>;
}

export function AnalyticsReport({ snapshot }: { snapshot: AnalyticsSnapshot }) {
  const { current, coverage, retry_trend } = snapshot;
  const maximum = Math.max(...retry_trend.map(row => row.attempts), 1);
  return <div className="space-y-4 min-w-0" data-testid="analytics-report" key={`${snapshot.project}:${snapshot.window}:${snapshot.captured_at}`}>
    <section className={`${card} space-y-2`} aria-label="Data coverage">
      <p className="text-sm font-medium text-zinc-100">Retained production HTTP delivery data</p>
      <p className="text-xs text-zinc-400">Captured {instant(snapshot.captured_at)} · {coverage.retention_days}-day retention policy.</p>
      <p className="text-xs text-zinc-400">{coverage.current_complete_by_retention ? 'The requested range is within the retention policy.' : 'The requested range is shortened to the available retention policy.'} Missing historical evidence is not reconstructed. Counts cover funded HTTP delivery cohorts, not billing totals or polling deliveries.</p>
    </section>
    <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
      {([
        ['Accepted events', numeric(current.events.accepted), 'Retained HTTP cohort'],
        ['Terminal success rate', rate(current), `${numeric(current.events.delivered)} delivered · ${numeric(current.events.failed)} failed`],
        ['End-to-end p95', ms(current.latency.end_to_end_ms.p95), `${numeric(current.latency.end_to_end_ms.samples)} measured samples`],
        ['Retry attempts', numeric(current.attempts.retried), `${numeric(current.events.recovered_after_retry)} recovered events`],
      ]).map(([label, value, description]) => <div key={label} className={`${card} space-y-2`}>
        <h2 className="text-xs text-zinc-400">{label}</h2><p className="text-xl font-semibold font-mono text-zinc-100">{value}</p><p className="text-xs text-zinc-400">{description}</p>
      </div>)}
    </div>
    <section className={`${card} space-y-3`} aria-labelledby="latency-heading">
      <h2 id="latency-heading" className="text-sm font-semibold text-zinc-100">Latency distribution</h2>
      <p className="text-xs text-zinc-400">Measured nearest-rank percentiles from retained samples. A dash means no measurement; it never means zero latency.</p>
      <LatencyTable metrics={current} label="Current latency distribution" />
    </section>
    <section className={`${card} space-y-3`} aria-labelledby="retry-heading">
      <h2 id="retry-heading" className="text-sm font-semibold text-zinc-100">Retry trends</h2>
      <p className="text-xs text-zinc-400">Recorded attempt completions in the current cohort. Retries are persisted attempts after the first attempt, not separate events.</p>
      <TableRegion label="Retry trend by UTC interval">
        <thead className="bg-[#09090b]"><tr><th scope="col" className={th}>Interval start (UTC)</th><th scope="col" className={th}>Attempts</th><th scope="col" className={th}>Retries</th><th scope="col" className={th}>Relative volume</th></tr></thead>
        <tbody className="divide-y divide-zinc-800">{retry_trend.map(row => <tr key={row.start}>
          <th scope="row" className={th}>{instant(row.start)}</th><td className={td}>{numeric(row.attempts)}</td><td className={td}>{numeric(row.retries)}</td>
          <td className="p-2.5 min-w-24"><div aria-hidden="true" className="h-3 rounded bg-zinc-900 overflow-hidden"><div className="h-full flex" style={{width: `${100 * row.attempts / maximum}%`}}><div className={completionColor.first} style={{width: `${row.attempts ? 100 * (row.attempts - row.retries) / row.attempts : 0}%`}} /><div className={completionColor.retry} style={{width: `${row.attempts ? 100 * row.retries / row.attempts : 0}%`}} /></div></div></td>
        </tr>)}</tbody>
      </TableRegion>
      <div role="group" aria-label="Retry trend legend" className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-zinc-400">
        <span className="inline-flex items-center gap-1.5">
          <span aria-hidden="true" className={`h-2.5 w-2.5 shrink-0 rounded-sm ${completionColor.first}`} />
          <span>First-attempt completions</span>
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span aria-hidden="true" className={`h-2.5 w-2.5 shrink-0 rounded-sm ${completionColor.retry}`} />
          <span>Retry completions</span>
        </span>
        <span>Exact counts are in the table.</span>
      </div>
    </section>
    <section className={`${card} space-y-3`} aria-label="Current HTTP outcomes"><OutcomeTables metrics={current} heading="Current" /></section>
    <ResourceTable rows={snapshot.destinations} groups={coverage.destination_groups} kind="destination" />
    <ResourceTable rows={snapshot.sources} groups={coverage.source_groups} kind="source" unattributed={coverage.source_unattributed_events} />
    <PeriodComparison snapshot={snapshot} />
  </div>;
}
