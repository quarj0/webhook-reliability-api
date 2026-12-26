'use client';

import { useEffect, useState } from 'react';
import { fetchLegacyDelivery, OperatorReportError } from './ops-api-client';
import { numFmt, timeFmt } from './ops-format';
import { KpiCard, Panel, StatusPill } from './ops-primitives';
import type { LegacyDeliverySnapshot, PeriodDays } from './ops-types';

const number=(value:number|undefined|null)=>value==null?'—':numFmt.format(value);

export function OpsLegacyDeliverySection({days,refreshRevision}:{days:PeriodDays;refreshRevision:number}) {
  const [page,setPage]=useState(1),[refresh,setRefresh]=useState(0);
  const [result,setResult]=useState<{revision:number;report:LegacyDeliverySnapshot}|null>(null);
  const [requestState,setState]=useState<'loading'|'ready'|'unavailable'|'denied'>('loading');
  const report=result?.revision===refreshRevision?result.report:null;
  const state=result&&result.revision!==refreshRevision?'loading':requestState;
  useEffect(()=>{
    const controller=new AbortController();
    setResult(null);setState('loading');
    void fetchLegacyDelivery(days,page,AbortSignal.any([controller.signal,AbortSignal.timeout(15000)]))
      .then(value=>{if(!controller.signal.aborted){setResult({revision:refreshRevision,report:value});setState('ready');}})
      .catch(error=>{if(!controller.signal.aborted){setResult(null);setState(error instanceof OperatorReportError&&error.accessDenied?'denied':'unavailable');}});
    return ()=>controller.abort();
  },[days,page,refresh,refreshRevision]);
  const clearReport=()=>{setResult(null);setState('loading');};
  const queue=report?.queue;
  const failureCount=report?.failed_count_lower_bound?`≥${number(report.failed_count_lower_bound)}`:number(report?.failed_count);
  return <>
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
      <KpiCard label="Due records" value={number(queue?.due)} meta="Legacy Django queue only"/>
      <KpiCard label="Scheduled retry" value={number(queue?.scheduled)} meta="Legacy Django queue only"/>
      <KpiCard label="In progress" value={number(queue?.delivering)} meta="Legacy Django queue only"/>
      <KpiCard label="Failed events" value={failureCount} meta={`${days}d · by acceptance date`}/>
    </div>
    <Panel>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 px-4 py-3">
        <h2 className="m-0 text-xs font-semibold">Failed deliveries (read-only diagnostics)</h2>
        <div className="flex gap-2">
          <StatusPill>{state==='ready'?'Legacy Django only':state==='loading'?'Loading':'Unavailable'}</StatusPill>
          <button type="button" onClick={()=>{clearReport();setRefresh(n=>n+1);}} className="rounded-md border border-zinc-700 px-2.5 py-1 text-xs">Refresh diagnostics</button>
        </div>
      </div>
      <p className="m-0 px-4 py-3 text-xs text-zinc-400">Retained legacy production records only, including internal canaries. The failure window uses event acceptance dates; the last attempt time is shown separately. Go fleet diagnostics are unavailable until its private metrics reader is commissioned; these are not fleet totals.</p>
      {queue&&<p className="m-0 px-4 pb-3 text-xs text-zinc-400">Expired delivery leases: {number(queue.expired)} · Oldest due: {queue.oldest_due_seconds===null?'—':number(queue.oldest_due_seconds)+'s'}</p>}
      {report&&<p className="m-0 px-4 pb-3 text-xs text-zinc-400">Diagnostics updated {timeFmt.format(new Date(report.as_of))} UTC.</p>}
      {report?.queue_lower_bound&&<p className="m-0 px-4 pb-3 text-xs text-amber-300">Queue exceeded the safe report bound ({number(report.queue_lower_bound)} or more); individual metrics are unavailable.</p>}
      {state!=='ready'&&<p role="status" className="m-0 px-4 pb-4 text-xs text-zinc-400">{state==='loading'?'Loading the authorized legacy report…':state==='denied'?'Operator access not verified. Sign in again through Cloudflare Access.':'Legacy delivery report unavailable. Retry diagnostics.'}</p>}
      {report&&<div className="overflow-x-auto">
        <table className="w-full border-collapse text-left text-xs">
          <thead><tr className="border-y border-zinc-800 bg-[#0c0c0e] font-mono text-[10px] uppercase tracking-wider text-zinc-500">
            {['Event ID','Workspace / project','Destination ID','HTTP / attempts','Last attempt (UTC)','Failure'].map(title=><th key={title} className="px-4 py-2.5 whitespace-nowrap">{title}</th>)}
          </tr></thead>
          <tbody>
            {report.failed_deliveries.length===0&&<tr><td colSpan={6} className="px-4 py-5 text-zinc-400">No retained failed legacy deliveries in this page and period.</td></tr>}
            {report.failed_deliveries.map(row=><tr key={row.eventId} className="border-b border-zinc-800 align-top">
              <td className="font-mono px-4 py-3">{row.eventId}</td>
              <td className="font-mono px-4 py-3">{row.workspaceId}<br/>{row.projectId}</td>
              <td className="font-mono px-4 py-3">{row.destinationId}</td>
              <td className="px-4 py-3">{row.httpStatus??'—'} / {row.attempts}</td>
              <td className="px-4 py-3 whitespace-nowrap">{row.lastAttemptAt?timeFmt.format(new Date(row.lastAttemptAt)):'—'}</td>
              <td className="px-4 py-3 min-w-48">{row.failure||'Failure classification unavailable'}</td>
            </tr>)}
          </tbody>
        </table>
      </div>}
      <div className="flex flex-wrap gap-2 items-center border-t border-zinc-800 px-4 py-3 text-xs">
        <button type="button" disabled={page===1||state==='loading'} onClick={()=>{clearReport();setPage(n=>n-1);}} className="rounded-md border border-zinc-700 px-2.5 py-1 disabled:opacity-40">Previous</button>
        <span>Page {page}</span>
        <button type="button" disabled={!report?.next_page||state!=='ready'} onClick={()=>{if(report?.next_page){setPage(report.next_page);clearReport();}}} className="rounded-md border border-zinc-700 px-2.5 py-1 disabled:opacity-40">Next</button>
        <a href="/legacy" className="ml-auto rounded-md border border-indigo-500/35 px-2.5 py-1 text-indigo-100">Open live staff console ↗</a>
      </div>
    </Panel>
  </>;
}
