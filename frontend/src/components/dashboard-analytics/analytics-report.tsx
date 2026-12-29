'use client';

import { useId, useState, type ReactNode } from 'react';
import { failureKinds, type AnalyticsResource, type AnalyticsSnapshot, type Latency, type Metrics } from '@/lib/advanced-analytics';
import { CategoricalBars, ChartTable, HorizontalBars, LatencyChart, RetryTrendChart, SeriesLegend, type SeriesChoice, instant, ms, numeric, rate, successRate } from './analytics-charts';

const card = 'rounded-xl bg-[#111113] border border-zinc-800 p-4 sm:p-5 min-w-0';
const th = 'p-2.5 text-left font-medium whitespace-nowrap text-zinc-400';
const td = 'p-2.5 text-zinc-200 font-mono whitespace-nowrap';
const select='rounded-md bg-[#09090b] border border-zinc-800 px-3 py-2 text-xs text-zinc-200 max-w-full min-w-0';
const button='rounded-md border border-zinc-800 px-3 py-1.5 bg-[#09090b] text-xs text-zinc-300 hover:bg-zinc-800';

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
  return <ChartTable label={label}><TableRegion label={label}>
    <thead className="bg-[#09090b]"><tr>{['Measurement', 'Samples', 'p50', 'p95', 'p99'].map(title => <th key={title} scope="col" className={th}>{title}</th>)}</tr></thead>
    <tbody className="divide-y divide-zinc-800">{stages.map(([name, row]) => <tr key={name}>
      <th scope="row" className={th}>{name}</th><td className={td}>{numeric(row.samples)}</td><td className={td}>{ms(row.p50)}</td><td className={td}>{ms(row.p95)}</td><td className={td}>{ms(row.p99)}</td>
    </tr>)}</tbody>
  </TableRegion></ChartTable>;
}

function OutcomeCharts({ metrics, heading }: { metrics: Metrics; heading: string }) {
  return <div className="grid grid-cols-1 md:grid-cols-2 gap-4 items-start">
    <section className="min-w-0 space-y-3">
      <h3 className="text-sm font-semibold text-zinc-100">HTTP status codes</h3>
      <p className="text-xs text-zinc-400">{numeric(metrics.attempts.with_http_status)} of {numeric(metrics.attempts.total)} attempts have a recorded HTTP response.</p>
      <CategoricalBars label={`${heading} HTTP status chart`} empty="No recorded HTTP status codes." rows={metrics.http_status.map(row=>({
        id:String(row.status),label:String(row.status),value:row.count,display:numeric(row.count),
        color:row.status>=500?'bg-rose-500':row.status>=400?'bg-amber-600':row.status>=300?'bg-zinc-500':row.status>=200?'bg-emerald-600':'bg-indigo-500',
      }))}/>
      {metrics.http_status.length>0&&<ChartTable label={`${heading} HTTP status codes`}><TableRegion label={`${heading} HTTP status codes`}>
        <thead className="bg-[#09090b]"><tr><th scope="col" className={th}>HTTP status</th><th scope="col" className={th}>Attempts</th></tr></thead>
        <tbody className="divide-y divide-zinc-800">{metrics.http_status.map(row => <tr key={row.status}><th scope="row" className={th}>{row.status}</th><td className={td}>{numeric(row.count)}</td></tr>)}</tbody>
      </TableRegion></ChartTable>}
    </section>
    <section className="min-w-0 space-y-3">
      <h3 className="text-sm font-semibold text-zinc-100">Failure breakdown</h3>
      <p className="text-xs text-zinc-400">Recorded unsuccessful attempt classifications. Counts are attempts, not unique failed events.</p>
      <CategoricalBars label={`${heading} failure breakdown chart`} empty="No recorded failure classifications." rows={metrics.failures.map(row=>({
        id:row.kind,label:failureKinds[row.kind],value:row.count,display:numeric(row.count),color:'bg-rose-500',
      }))}/>
      {metrics.failures.length>0&&<ChartTable label={`${heading} failure breakdown`}><TableRegion label={`${heading} failure breakdown`}>
        <thead className="bg-[#09090b]"><tr><th scope="col" className={th}>Classification</th><th scope="col" className={th}>Attempts</th></tr></thead>
        <tbody className="divide-y divide-zinc-800">{metrics.failures.map(row => <tr key={row.kind}><th scope="row" className={th}>{failureKinds[row.kind]}</th><td className={td}>{numeric(row.count)}</td></tr>)}</tbody>
      </TableRegion></ChartTable>}
    </section>
  </div>;
}

const resourceMeasures={
  accepted:{label:'Accepted events',unit:'events',value:(m:Metrics)=>m.events.accepted,display:(m:Metrics)=>numeric(m.events.accepted)},
  success:{label:'Terminal success rate (lowest first)',unit:'%',value:successRate,display:rate},
  p95:{label:'End-to-end p95 (highest first)',unit:'ms',value:(m:Metrics)=>m.latency.end_to_end_ms.p95,display:(m:Metrics)=>ms(m.latency.end_to_end_ms.p95)},
  retries:{label:'Retry attempts',unit:'attempts',value:(m:Metrics)=>m.attempts.retried,display:(m:Metrics)=>numeric(m.attempts.retried)},
} as const;
type ResourceMeasure=keyof typeof resourceMeasures;
function ResourcePerformance({ rows, groups, kind, unattributed }: {
  rows: AnalyticsResource[]; groups: number; kind: 'destination' | 'source'; unattributed?: number;
}) {
  const label = kind === 'destination' ? 'Destination' : 'Source';
  const [selected, setSelected] = useState('');
  const [metric,setMetric]=useState<ResourceMeasure>('accepted');
  const [expanded,setExpanded]=useState(false);
  const heading = useId(), control=useId(), details = rows.find(row => row.id === selected);
  const measure=resourceMeasures[metric];
  const sorted=[...rows].sort((a,b)=>{
    const av=measure.value(a),bv=measure.value(b);
    if(av===null||bv===null)return av===bv?a.id.localeCompare(b.id):av===null?1:-1;
    return (metric==='success'?av-bv:bv-av)||a.id.localeCompare(b.id);
  });
  const shown=expanded?sorted:sorted.slice(0,10);
  return <section className={`${card} space-y-4`} aria-labelledby={heading}>
    <div>
      <h2 id={heading} className="text-sm font-semibold text-zinc-100">Per-{kind} performance</h2>
      <p className="text-xs text-zinc-400 mt-1">{numeric(rows.length)} of {numeric(groups)} {kind} groups available. {groups > rows.length ? 'Only the top 100 groups by accepted events are returned.' : 'All retained groups were returned.'}</p>
      {unattributed !== undefined && <p className="text-xs text-zinc-400 mt-1">{numeric(unattributed)} accepted events have no verified source attribution (including direct outbound submissions).</p>}
      {rows.length > 0 && <p className="text-xs text-zinc-400 mt-1">Historical resources are identified by their recorded IDs.</p>}
    </div>
    {rows.length===0?<p className="text-sm text-zinc-400">No retained {kind} performance records.</p>:<>
      <div className="flex flex-wrap items-center gap-2 justify-between">
        <label htmlFor={control} className="text-xs text-zinc-400">Compare {kind}s by</label>
        <select id={control} className={select} value={metric} onChange={e=>setMetric(e.target.value as ResourceMeasure)}>
          {Object.entries(resourceMeasures).map(([id,value])=><option value={id} key={id}>{value.label}</option>)}
        </select>
      </div>
      <HorizontalBars label={`${label} performance chart`} unit={measure.unit} maximum={metric==='success'?100:undefined} empty="" rows={
        shown.map(row=>({id:row.id,label:row.id,value:measure.value(row),display:measure.display(row),
          color:metric==='success'?'bg-emerald-600':metric==='p95'?'bg-amber-600':'bg-indigo-500',
          description:<>{numeric(row.events.accepted)} accepted · {numeric(row.events.delivered)} delivered · {numeric(row.events.failed)} failed · {rate(row)} terminal success · p95 {ms(row.latency.end_to_end_ms.p95)} ({numeric(row.latency.end_to_end_ms.samples)} samples) · {numeric(row.attempts.retried)} retries</>,
          action:<button type="button" aria-expanded={selected===row.id} aria-label={`Inspect ${kind} ${row.id}`} onClick={()=>setSelected(s=>s===row.id?'':row.id)} className="text-xs text-indigo-400 hover:underline">{selected===row.id?'Close details':'Inspect details'}</button>,
        }))
      }/>
      {rows.length>10&&<div className="flex flex-wrap gap-2 justify-between items-center text-xs text-zinc-400"><span>Showing {shown.length} of {rows.length} returned groups.</span>
        <button type="button" className={button} aria-expanded={expanded} onClick={()=>setExpanded(v=>!v)}>{expanded?'Show fewer groups':'Show all groups'}</button></div>}
      <ChartTable label={`${label} performance`}><TableRegion label={`${label} performance`}>
        <thead className="bg-[#09090b]"><tr>{[`${label} ID`, 'Accepted', 'Delivered', 'Failed', 'Success rate', 'Retries', 'End-to-end p50', 'End-to-end p95', 'End-to-end p99', 'Samples'].map(title => <th scope="col" key={title} className={th}>{title}</th>)}</tr></thead>
        <tbody className="divide-y divide-zinc-800">{sorted.map(row => <tr key={row.id}>
          <th scope="row" className={`${th} font-mono text-zinc-200`}>{row.id}</th>
          <td className={td}>{numeric(row.events.accepted)}</td><td className={td}>{numeric(row.events.delivered)}</td><td className={td}>{numeric(row.events.failed)}</td>
          <td className={td}>{rate(row)}</td><td className={td}>{numeric(row.attempts.retried)}</td>
          <td className={td}>{ms(row.latency.end_to_end_ms.p50)}</td><td className={td}>{ms(row.latency.end_to_end_ms.p95)}</td><td className={td}>{ms(row.latency.end_to_end_ms.p99)}</td>
          <td className={td}>{numeric(row.latency.end_to_end_ms.samples)}</td>
        </tr>)}</tbody>
      </TableRegion></ChartTable>
    </>}
    {details && <div className="rounded-lg border border-zinc-800 bg-[#09090b] p-3 space-y-4">
      <h3 className="text-sm font-semibold text-zinc-100">{label} {details.id}</h3>
      <LatencyChart metrics={details} label={`${label} latency distribution`}/>
      <LatencyTable metrics={details} label={`${label} latency distribution`} />
      <OutcomeCharts metrics={details} heading={label} />
    </div>}
  </section>;
}

type ComparisonMeasure={name:string;unit:string;value:(m:Metrics)=>number|null;format:(m:Metrics)=>string;maximum?:number};
const countMeasure=(name:string,unit:string,get:(m:Metrics)=>number):ComparisonMeasure=>({name,unit,value:get,format:m=>numeric(get(m))});
const latencyMeasure=(key:'p50'|'p95'|'p99'):ComparisonMeasure=>({name:`End-to-end ${key}`,unit:'ms',value:m=>m.latency.end_to_end_ms[key],format:m=>ms(m.latency.end_to_end_ms[key])});
const measures:ComparisonMeasure[]=[
  countMeasure('Accepted HTTP events','events',m=>m.events.accepted),countMeasure('Delivered','events',m=>m.events.delivered),
  countMeasure('Failed','events',m=>m.events.failed),countMeasure('Pending / delivering','events',m=>m.events.pending),
  { name:'Terminal success rate',unit:'%',value:successRate,format:rate,maximum:100 },
  countMeasure('Recorded attempts','attempts',m=>m.attempts.total),countMeasure('Retry attempts','attempts',m=>m.attempts.retried),
  countMeasure('Recovered after retry','events',m=>m.events.recovered_after_retry),latencyMeasure('p50'),latencyMeasure('p95'),latencyMeasure('p99'),
  countMeasure('End-to-end samples','samples',m=>m.latency.end_to_end_ms.samples),
];
function PeriodComparison({ snapshot }: { snapshot: AnalyticsSnapshot }) {
  const { current, previous } = snapshot;
  const [series,setSeries]=useState<SeriesChoice<'current'|'previous'>>('all');
  return <section className={`${card} space-y-4`} aria-labelledby="period-comparison-heading">
    <h2 id="period-comparison-heading" className="text-sm font-semibold text-zinc-100">Period comparison</h2>
    <p className="text-xs text-zinc-400">Current cohort: {instant(current.start)} to {instant(current.end)}.</p>
    {previous ? <p className="text-xs text-zinc-400">Previous cohort: {instant(previous.start)} to {instant(previous.end)}. Both cohorts show recorded outcomes as of capture, not historical point-in-time states.</p> :
      <p className="text-xs text-zinc-400">The previous full time range is outside the retained history. Comparison is unavailable.</p>}
    {previous&&<>
      <p className="text-xs text-zinc-400">Each metric has its own zero-based scale so different units are never compared on one axis. Percentages use 0–100%.</p>
      <SeriesLegend label="Period comparison legend" series={[
        {id:'current',label:'Current',color:'bg-indigo-500'},
        {id:'previous',label:'Previous',color:'bg-zinc-500',shape:'rounded-sm'},
      ]} selected={series} onChange={setSeries} scaleNote="Each metric retains the shared current and previous scale."/>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3" role="group" aria-label="Current and previous period charts">
        {measures.filter((_,i)=>[0,1,2,4,6,9].includes(i)).map(measure=><div key={measure.name} className="rounded-lg border border-zinc-800 p-3 space-y-2 min-w-0">
          <h3 className="text-xs font-semibold">{measure.name}</h3>
          <HorizontalBars label={`${measure.name} comparison`} unit={measure.unit} maximum={measure.maximum??Math.max(0,measure.value(current)??0,measure.value(previous)??0)} empty="" rows={[
            {id:'current',label:'Current',value:measure.value(current),display:measure.format(current),color:'bg-indigo-500'},
            {id:'previous',label:'Previous',value:measure.value(previous),display:measure.format(previous),color:'bg-zinc-500'},
          ].filter(row=>series==='all'||row.id===series)}/>
        </div>)}
      </div>
    </>}
    <ChartTable label="Current and previous period comparison"><TableRegion label="Current and previous period comparison">
      <thead className="bg-[#09090b]"><tr><th scope="col" className={th}>Measurement</th><th scope="col" className={th}>Current</th><th scope="col" className={th}>Previous</th></tr></thead>
      <tbody className="divide-y divide-zinc-800">{measures.map(({name,format}) => <tr key={name}>
        <th scope="row" className={th}>{name}</th><td className={td}>{format(current)}</td><td className={td}>{previous ? format(previous) : '—'}</td>
      </tr>)}</tbody>
    </TableRegion></ChartTable>
    {previous && <div className="border-t border-zinc-800 pt-4 space-y-3">
      <h3 className="text-sm font-semibold text-zinc-100">Previous latency distribution</h3>
      <LatencyChart metrics={previous} label="Previous latency distribution"/>
      <LatencyTable metrics={previous} label="Previous latency distribution" />
    </div>}
  </section>;
}

export function AnalyticsReport({ snapshot }: { snapshot: AnalyticsSnapshot }) {
  const { current, coverage, retry_trend } = snapshot;
  return <div className="space-y-4 min-w-0" data-testid="analytics-report" key={`${snapshot.project}:${snapshot.window}`}>
    <section className={`${card} space-y-2`} aria-label="Data coverage">
      <p className="text-sm font-medium text-zinc-100">Retained production HTTP delivery data</p>
      <p className="text-xs text-zinc-400">Captured {instant(snapshot.captured_at)} · {coverage.retention_days}-day retention policy.</p>
      <p className="text-xs text-zinc-400">{coverage.current_complete_by_retention ? 'The requested range is within the retention policy.' : 'The requested range is shortened to the available retention policy.'} Missing historical evidence is not reconstructed. Counts cover funded HTTP delivery cohorts, not billing totals or polling deliveries.</p>
    </section>
    <div className="grid grid-cols-2 xl:grid-cols-4 gap-4">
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
      <p className="text-xs text-zinc-400">Measured nearest-rank percentiles and exact interval counts from retained samples. A dash means no measurement; it never means zero latency.</p>
      <LatencyChart metrics={current} label="Current latency distribution"/>
      <LatencyTable metrics={current} label="Current latency distribution" />
    </section>
    <section className={`${card} space-y-3`} aria-labelledby="retry-heading">
      <h2 id="retry-heading" className="text-sm font-semibold text-zinc-100">Retry trends</h2>
      <p className="text-xs text-zinc-400">Recorded attempt completions in the current cohort. Retries are persisted attempts after the first attempt, not separate events.</p>
      <RetryTrendChart rows={retry_trend}/>
      <ChartTable label="Retry trend by UTC interval"><TableRegion label="Retry trend by UTC interval">
        <thead className="bg-[#09090b]"><tr><th scope="col" className={th}>Interval start (UTC)</th><th scope="col" className={th}>Attempts</th><th scope="col" className={th}>First attempts</th><th scope="col" className={th}>Retries</th></tr></thead>
        <tbody className="divide-y divide-zinc-800">{retry_trend.map(row => <tr key={row.start}>
          <th scope="row" className={th}>{instant(row.start)}</th><td className={td}>{numeric(row.attempts)}</td><td className={td}>{numeric(row.attempts-row.retries)}</td><td className={td}>{numeric(row.retries)}</td>
        </tr>)}</tbody>
      </TableRegion></ChartTable>
    </section>
    <section className={`${card} space-y-3`} aria-label="Current HTTP outcomes"><OutcomeCharts metrics={current} heading="Current" /></section>
    <ResourcePerformance rows={snapshot.destinations} groups={coverage.destination_groups} kind="destination" />
    <ResourcePerformance rows={snapshot.sources} groups={coverage.source_groups} kind="source" unattributed={coverage.source_unattributed_events} />
    <PeriodComparison snapshot={snapshot} />
  </div>;
}
