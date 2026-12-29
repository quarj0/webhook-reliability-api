'use client';

import { useRef, useState, type ReactNode } from 'react';
import type { AnalyticsSnapshot, Latency, Metrics } from '@/lib/advanced-analytics';

export const numeric=(n:number)=>n.toLocaleString();
export const ms=(n:number|null)=>n===null?'—':`${n.toLocaleString(undefined,{maximumFractionDigits:3})} ms`;
export const instant=(n:string)=>new Intl.DateTimeFormat(undefined,{dateStyle:'medium',timeStyle:'short',timeZone:'UTC'}).format(new Date(n))+' UTC';
export const successRate=(m:Metrics)=>{
  const terminal=m.events.delivered+m.events.failed;
  return terminal?100*m.events.delivered/terminal:null;
};
export const rate=(m:Metrics)=>successRate(m)===null?'—':`${successRate(m)!.toFixed(2)}%`;

const button='rounded-md border border-zinc-800 px-3 py-1.5 bg-[#09090b] text-xs text-zinc-300 hover:bg-zinc-800 focus-visible:outline-2 focus-visible:outline-indigo-400';
const track='rounded-full bg-zinc-800 overflow-hidden';
type BarRow={id:string;label:string;value:number|null;display:string;color?:string;description?:ReactNode;action?:ReactNode};
export function HorizontalBars({rows,label,maximum,unit,empty}:{
  rows:BarRow[];label:string;maximum?:number;unit:string;empty:string;
}){
  const max=maximum??Math.max(0,...rows.map(row=>row.value??0));
  const measured=rows.some(row=>row.value!==null);
  if(!rows.length)return <p className="text-sm text-zinc-400">{empty}</p>;
  return <div className="space-y-3" role="group" aria-label={label}>
    {measured?<div aria-hidden="true" className="flex justify-between text-[11px] text-zinc-400 font-mono">
      <span>0 {unit}</span><span>{numeric(max)} {unit}</span>
    </div>:<p className="text-xs text-zinc-400">No recorded measurements.</p>}
    <ul className="space-y-3">
      {rows.map(row=><li key={row.id} className="min-w-0 space-y-1.5">
        <div className="flex flex-wrap items-start gap-x-2 gap-y-1 justify-between">
          <span className="min-w-0 text-xs text-zinc-300 break-all">{row.label}</span>
          <span className="font-mono text-xs text-zinc-100 shrink-0" title={row.display}>{row.display}</span>
        </div>
        {row.value!==null&&<div className={track+' h-2.5'} aria-hidden="true">
          {row.value>0&&<div className={(row.color??'bg-indigo-500')+' h-full rounded-full'} style={{width:`${max?100*row.value/max:0}%`}}/>}
        </div>}
        {row.description&&<div className="text-[11px] text-zinc-400 leading-relaxed">{row.description}</div>}
        {row.action}
      </li>)}
    </ul>
  </div>;
}
export function ChartTable({label,children}:{label:string;children:ReactNode}){
  return <details className="min-w-0 rounded-lg border border-zinc-800 bg-[#09090b]">
    <summary className="cursor-pointer px-3 py-2 text-xs font-medium text-zinc-300" aria-label={`Show exact ${label} table`}>Show exact values</summary>
    <div className="p-2 pt-0">{children}</div>
  </details>;
}
export function CategoricalBars({rows,label,empty,limit=12}:{rows:BarRow[];label:string;empty:string;limit?:number}){
  const [expanded,setExpanded]=useState(false);
  const sorted=[...rows].sort((a,b)=>(b.value??-1)-(a.value??-1)||a.label.localeCompare(b.label));
  const shown=expanded?sorted:sorted.slice(0,limit);
  return <div className="space-y-3">
    <HorizontalBars rows={shown} label={label} unit="attempts" empty={empty}/>
    {rows.length>limit&&<div className="flex flex-wrap justify-between gap-2 text-xs text-zinc-400">
      <span>Showing {shown.length} of {rows.length} categories.</span>
      <button type="button" className={button} aria-expanded={expanded} onClick={()=>setExpanded(v=>!v)}>{expanded?'Show fewer categories':'Show all categories'}</button>
    </div>}
  </div>;
}

const stages=[
  ['end_to_end_ms','End-to-end delivery'],
  ['dispatch_ms','Dispatch duration'],
  ['receiver_ms','Receiver response'],
] as const;
type Stage=typeof stages[number][0];
function histogramLabel(bin:{lower_ms:number;upper_ms:number|null}, compact=false){
  const display=(value:number)=>compact&&value>=1000?`${value/1000}k`:numeric(value);
  return bin.upper_ms===null?`≥ ${display(bin.lower_ms)}`:`${display(bin.lower_ms)}–<${display(bin.upper_ms)}`;
}
function Histogram({latency,label}:{latency:Latency;label:string}){
  const bins=latency.histogram!;
  const maximum=Math.max(1,...bins.map(b=>b.count));
  return <div className="space-y-3" role="group" aria-label={label}>
    <p className="text-xs text-zinc-400">Measured sample counts per interval (ms). Lower bound inclusive, upper bound exclusive. Intervals can differ in width.</p>
    <p className="text-[11px] font-mono text-zinc-400" aria-hidden="true">Scale: 0–{numeric(maximum)} {maximum===1?'sample':'samples'} per interval</p>
    <div className="grid grid-cols-1 lg:grid-cols-10 gap-2 lg:gap-1">
      {bins.map(bin=>{
        const label=histogramLabel(bin);
        const pct=`${100*bin.count/maximum}%`;
        return <div key={bin.lower_ms} tabIndex={0} role="img" aria-label={`${label} ms: ${numeric(bin.count)} ${bin.count===1?'sample':'samples'}`}
          className="min-w-0 grid grid-cols-[minmax(0,5.75rem)_1fr_auto] lg:grid-cols-1 lg:gap-1 items-center gap-2 rounded focus-visible:outline-2 focus-visible:outline-indigo-400"
          title={`${label} ms · ${numeric(bin.count)} ${bin.count===1?'sample':'samples'}`}>
          <span className="text-[11px] lg:text-center lg:order-3 text-zinc-400 font-mono break-all">{histogramLabel(bin,true)}</span>
          <div className={track+' h-3 lg:hidden'} aria-hidden="true"><div className="h-full bg-indigo-500 rounded-full" style={{width:pct}}/></div>
          <div className="hidden lg:flex lg:order-2 h-32 border-b border-zinc-700 items-end justify-center overflow-hidden" aria-hidden="true">
            <div className="w-2/3 bg-indigo-500 rounded-t" style={{height:pct}}/>
          </div>
          <span className="text-xs font-mono text-zinc-100 lg:order-1 lg:text-center">{numeric(bin.count)}</span>
        </div>;
      })}
    </div>
  </div>;
}
export function LatencyChart({metrics,label}:{metrics:Metrics;label:string}){
  const [stage,setStage]=useState<Stage>('end_to_end_ms');
  const latency=metrics.latency[stage];
  const stageName=stages.find(([id])=>id===stage)![1];
  return <div className="space-y-3 min-w-0">
    <div role="group" aria-label={`${label} measurement`} className="flex flex-wrap gap-1.5">
      {stages.map(([id,name])=><button type="button" key={id} aria-pressed={stage===id} onClick={()=>setStage(id)}
        className={stage===id?'rounded-md px-3 py-1.5 bg-indigo-600 text-white text-xs font-medium':button}>{name}</button>)}
    </div>
    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
      {[['Samples',numeric(latency.samples)],['p50',ms(latency.p50)],['p95',ms(latency.p95)],['p99',ms(latency.p99)]].map(([name,value])=>
        <div key={name} className="rounded-md border border-zinc-800 bg-[#09090b] p-2.5 min-w-0"><p className="text-zinc-400">{name}</p><p className="font-mono text-zinc-100 mt-1 break-all">{value}</p></div>)}
    </div>
    {latency.samples===0?<p role="status" className="text-sm text-zinc-400">No measured latency samples for {stageName.toLowerCase()} in this period.</p>:
      latency.histogram?<Histogram latency={latency} label={`${label} histogram`}/>:
      <div className="space-y-2">
        <p className="text-xs text-zinc-400">Measured percentile profile. This response does not include histogram bins.</p>
        <HorizontalBars label={`${label} percentile profile`} unit="ms" empty="No measured percentiles." rows={
          (['p50','p95','p99'] as const).map(key=>({id:key,label:key,value:latency[key],display:ms(latency[key])}))
        }/>
      </div>}
  </div>;
}

export type SeriesChoice<T extends string> = T | 'all';
export function SeriesLegend<T extends string>({label,series,selected,onChange,scaleNote,detailNote}:{
  label:string;series:readonly {id:T;label:string;color:string;shape?:string}[];
  selected:SeriesChoice<T>;onChange:(selection:SeriesChoice<T>)=>void;scaleNote:string;detailNote?:string;
}){
  const active=series.find(item=>item.id===selected);
  const pointerType=useRef('');
  return <div className="space-y-2">
    <div role="group" aria-label={label} className="flex flex-wrap items-center gap-2 text-xs">
      {series.map(item=><button key={item.id} type="button" aria-pressed={selected==='all'||selected===item.id}
        className={button+' inline-flex items-center gap-1.5 min-h-9 '+(selected===item.id?'ring-1 ring-indigo-400':'')}
        onPointerDown={event=>{pointerType.current=event.pointerType;}}
        onClick={event=>{if(pointerType.current!=='mouse'||event.detail<2)onChange(selected===item.id?'all':item.id);}}
        onDoubleClick={()=>{const other=series.find(candidate=>candidate.id!==item.id);if(pointerType.current==='mouse'&&series.length===2&&other)onChange(other.id);}}>
        <span aria-hidden="true" className={'h-2.5 w-2.5 shrink-0 '+item.color+' '+(item.shape??'rounded-full')}/>
        <span className={selected!=='all'&&selected!==item.id?'line-through':''}>{item.label}</span>
      </button>)}
      <button type="button" className={button+' min-h-9 disabled:opacity-50 disabled:cursor-default'} disabled={selected==='all'} onClick={()=>onChange('all')}>Show all</button>
      {detailNote&&<span className="text-zinc-400">{detailNote}</span>}
    </div>
    <p className="text-xs text-zinc-400">Select a legend item to isolate it; select again to restore both. Double-click with a mouse to show the other series.</p>
    <p className="text-xs text-zinc-400" aria-live="polite">{active?`Showing only ${active.label.toLowerCase()}.`:'Showing both series.'} {scaleNote}</p>
  </div>;
}

const retrySeries=[
  {id:'first',label:'First-attempt completions',color:'bg-indigo-500'},
  {id:'retry',label:'Retry completions',color:'bg-amber-600',shape:'rotate-45'},
] as const;
export function RetryTrendChart({rows}:{rows:AnalyticsSnapshot['retry_trend']}){
  const [active,setActive]=useState(0);
  const [series,setSeries]=useState<SeriesChoice<'first'|'retry'>>('all');
  const showFirst=series!=='retry',showRetry=series!=='first';
  const selected=rows[Math.min(active,rows.length-1)];
  const max=Math.max(1,...rows.flatMap(row=>[row.attempts-row.retries,row.retries]));
  const top=Math.ceil(max/2)*2;
  const x=(i:number)=>rows.length===1?160:8+304*i/(rows.length-1);
  const y=(count:number)=>152-144*count/top;
  const path=(get:(row:typeof rows[number])=>number)=>rows.map((row,i)=>`${i?'L':'M'} ${x(i)} ${y(get(row))}`).join(' ');
  const short=(value:string)=>new Intl.DateTimeFormat(undefined,{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',timeZone:'UTC'}).format(new Date(value));
  return <figure className="space-y-3 min-w-0" aria-label="Retry trend line chart" data-testid="retry-trend-chart">
    <div className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-2">
      <div className="flex flex-col justify-between text-[11px] text-zinc-400 font-mono py-1.5" aria-hidden="true">
        <span>{numeric(top)}</span><span>{numeric(top/2)}</span><span>0</span>
      </div>
      <div className="relative min-w-0 h-44 sm:h-56" role="group" aria-label="Attempt completions over UTC intervals">
        <svg viewBox="0 0 320 160" preserveAspectRatio="none" className="w-full h-full" aria-hidden="true">
          {[8,80,152].map(value=><line key={value} x1="0" x2="320" y1={value} y2={value} stroke="currentColor" className="text-zinc-700" strokeWidth="1" vectorEffect="non-scaling-stroke"/>)}
          {showFirst&&<path d={path(r=>r.attempts-r.retries)} fill="none" className="stroke-indigo-500" strokeWidth="2.5" vectorEffect="non-scaling-stroke" data-series="first"/>}
          {showRetry&&<path d={path(r=>r.retries)} fill="none" className="stroke-amber-600" strokeWidth="2.5" strokeDasharray="5 4" vectorEffect="non-scaling-stroke" data-series="retry"/>}
        </svg>
        {rows.map((row,i)=>{
          const detail=`${instant(row.start)}: ${numeric(row.attempts-row.retries)} first-attempt completions, ${numeric(row.retries)} retry completions`;
          return <button key={row.start} type="button" aria-label={detail} title={detail} onFocus={()=>setActive(i)} onMouseEnter={()=>setActive(i)} onClick={()=>setActive(i)}
            className="absolute top-0 h-full w-5 -translate-x-1/2 rounded focus-visible:outline-2 focus-visible:outline-indigo-400"
            style={{left:`${x(i)/320*100}%`}}>
            {showFirst&&<span className="absolute left-1/2 size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-indigo-500" style={{top:`${y(row.attempts-row.retries)/160*100}%`}} aria-hidden="true"/>}
            {showRetry&&<span className="absolute left-1/2 size-2.5 -translate-x-1/2 -translate-y-1/2 rotate-45 bg-amber-600" style={{top:`${y(row.retries)/160*100}%`}} aria-hidden="true"/>}
          </button>;
        })}
      </div>
      <span aria-hidden="true"/>
      <div className="flex justify-between gap-2 text-[11px] text-zinc-400 font-mono min-w-0"><span>{short(rows[0].start)}</span>{rows.length>1&&<span className="text-right">{short(rows.at(-1)!.start)}</span>}</div>
    </div>
    <SeriesLegend label="Retry trend legend" series={retrySeries} selected={series} onChange={setSeries}
      scaleNote="The original shared scale stays fixed." detailNote="Exact counts are in the table."/>
    {rows.length>1&&<label className="flex flex-col gap-1.5 text-xs text-zinc-400">
      Inspect UTC interval
      <input type="range" min={0} max={rows.length-1} value={Math.min(active,rows.length-1)} onChange={event=>setActive(Number(event.currentTarget.value))}
        aria-valuetext={instant(selected.start)} className="w-full accent-indigo-500"/>
    </label>}
    <div role="status" className="rounded-lg border border-zinc-800 bg-[#09090b] p-3 text-xs text-zinc-300">
      <p className="font-mono text-zinc-400">{instant(selected.start)}</p>
      <p className="mt-1">{numeric(selected.attempts)} total attempts · {numeric(selected.attempts-selected.retries)} first-attempt · {numeric(selected.retries)} retries</p>
      {series!=='all'&&<p className="mt-1 text-zinc-400">Exact interval values include both series.</p>}
    </div>
    {rows.every(row=>row.attempts===0)&&<p className="text-xs text-zinc-400">No recorded attempt completions in this period.</p>}
  </figure>;
}
