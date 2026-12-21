'use client';
import React from 'react';
import { numFmt,ghsFmt,timeFmt } from './ops-format';
import { KpiCard,Panel,StatusPill,VIEW_META } from './ops-primitives';
import { OpsOverviewSection } from './ops-overview-section';
import { OpsSidebar } from './ops-sidebar';
import { OpsSystemSection } from './ops-system-section';
import { OpsTopbar } from './ops-topbar';
import { useOpsState } from './use-ops-state';

function UnavailablePanel({ title,description,columns,legacy }: {title:string;description:string;columns?:string[];legacy?:boolean}) {
  return <Panel>
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 px-4 py-3">
      <h2 className="m-0 text-xs font-semibold">{title}</h2><StatusPill>Not connected</StatusPill>
    </div>
    {columns && <div className="overflow-x-auto"><table className="w-full border-collapse text-left"><thead><tr className="border-b border-zinc-800 bg-[#0c0c0e] font-mono text-[10px] uppercase tracking-wider text-zinc-500">{columns.map(c=><th key={c} className="px-4 py-2.5">{c}</th>)}</tr></thead><tbody><tr><td colSpan={columns.length} className="px-4 py-5 text-xs text-zinc-400">{description}</td></tr></tbody></table></div>}
    {!columns && <p className="m-0 px-4 py-5 text-xs text-zinc-400">{description}</p>}
    {legacy && <div className="border-t border-zinc-800 px-4 py-3"><a href="/legacy" className="rounded-md border border-indigo-500/35 bg-indigo-500/15 px-2.5 py-1.5 text-xs text-indigo-100">Open live staff console ↗</a></div>}
  </Panel>;
}

export function HookstrideOpsDashboard({environmentLabel='Production'}: {environmentLabel?:string}) {
  const s=useOpsState(), {snapshot,operations,view,days,status}=s;
  const number=(value:number|undefined)=>value===undefined?'—':numFmt.format(value);
  const money=(value:number|undefined)=>value===undefined?'—':ghsFmt.format(value/100);
  const downloadReport=()=>{
    if(!snapshot) return;
    const csv=['date,accepted,delivered,failed,recovered',...snapshot.delivery.daily.map(row=>[row.date,row.accepted,row.delivered,row.failed,row.recovered].join(','))].join('\n');
    const url=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'}));
    const a=document.createElement('a');a.href=url;a.download=`hookstride-django-delivery-${days}d.csv`;a.click();URL.revokeObjectURL(url);
  };
  return <div className="flex min-h-screen bg-[#09090b] text-zinc-100 antialiased">
    <OpsSidebar view={view} sidebarOpen={s.sidebarOpen} navItems={s.navItems} operations={operations} activeIncidentCount={null} globalHealthOk={operations?.service.state==='operational'} backupAgeMin={s.backupAgeMin} onSelectView={s.setView} onClose={()=>s.setSidebarOpen(false)}/>
    <div className="flex min-w-0 flex-1 flex-col">
      <OpsTopbar view={view} days={days} reportReady={status==='ready'} environmentLabel={environmentLabel} autoRefresh={s.autoRefresh} onToggleSidebar={()=>s.setSidebarOpen(v=>!v)} onChangeDays={s.changeDays} onToggleAutoRefresh={()=>s.setAutoRefresh(v=>!v)} onRefresh={()=>void s.refresh(days)} onExportCsv={downloadReport}/>
      <main className="mx-auto grid w-full max-w-360 gap-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-zinc-800 bg-[#111113] px-3.5 py-2.5 text-xs text-zinc-400" role="status">
          <span>{status==='ready'&&snapshot?`Updated ${timeFmt.format(new Date(snapshot.as_of))} UTC · ${number(snapshot.test_workspaces_excluded)} test workspaces excluded.`:status==='loading'?'Loading authorized production report…':status==='denied'?'Operator access not verified. Sign in again through Cloudflare Access.':'Production report unavailable. Retry without using estimated data.'}</span>
          <code className="rounded border border-zinc-800 bg-[#09090b] px-2 py-0.5 font-mono text-[11px]">{VIEW_META[view].endpoint}</code>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-indigo-500/30 bg-indigo-500/10 px-4 py-3 text-xs text-indigo-100">
          <span>New operations console · Live aggregate reports only. Delivery counts and queue gauges cover retained Django records, not the full Go fleet. Unconnected controls do not make changes.</span>
          <a href="/legacy" className="whitespace-nowrap rounded-md border border-indigo-500/35 bg-indigo-500/15 px-2.5 py-1.5">Open live staff console ↗</a>
        </div>
        {view==='overview' && (snapshot?<OpsOverviewSection snapshot={snapshot} days={days} attentionItems={s.attentionItems} openSupportCount={snapshot.support.open} flaggedRefundCount={snapshot.billing.refunds_for_review} maxAccepted={Math.max(1,...snapshot.delivery.daily.map(r=>Math.max(r.accepted,r.delivered)))} onNavigate={s.setView}/>:<>
          <UnavailablePanel title="Needs attention" description="An authorized report is required for verified attention signals."/>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">{['Accepted events','Delivered','Permanent failures','Open support'].map(label=><KpiCard key={label} label={label} value="—" meta="Awaiting verified report"/>)}</div>
          <UnavailablePanel title="Webhook delivery by acceptance date" description="No verified report is available."/>
          <div className="grid gap-4 lg:grid-cols-2"><UnavailablePanel title="Growth" description="Awaiting verified report."/><UnavailablePanel title="Billing snapshot" description="Awaiting verified report."/></div>
        </>)}
        {view==='delivery' && <>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <KpiCard label="Ready now" value={number(snapshot?.delivery.queue.due)} meta="Django queue only"/>
            <KpiCard label="Scheduled retry" value={number(snapshot?.delivery.queue.scheduled)} meta="Django queue only"/>
            <KpiCard label="In progress" value={number(snapshot?.delivery.queue.delivering)} meta="Django queue only"/>
            <KpiCard label="Failed / DLQ" value="—" meta="Fleet diagnostics not connected"/>
          </div>
          <UnavailablePanel title="Failed deliveries (read-only diagnostics)" columns={['Event','Workspace','Destination','Error','State','Actions']} description="Fleet-wide diagnostic records are not connected. Use the live staff console for its existing project-scoped diagnostic views." legacy/>
          <UnavailablePanel title="Durable polling streams" columns={['Workspace / Project','Consumer group','Backlog','Oldest unack','Retention floor','Health']} description="Consumer group telemetry is not connected."/>
        </>}
        {view==='workspaces'&&<UnavailablePanel title="Workspaces & tenants" columns={['Workspace','Plan','Events','Quota','Status','Actions']} description="Workspace inventory and new administrative actions are not connected. Existing authorized customer and project tools remain available in the live staff console." legacy/>}
        {view==='billing'&&<>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <KpiCard label="Confirmed charges" value={money(snapshot?.billing.charges_minor)} meta={`${days}d · GHS`}/>
            <KpiCard label="Processed refunds" value={money(snapshot?.billing.refunds_minor)} meta="Recorded by current API"/>
            <KpiCard label="Flagged refunds" value={number(snapshot?.billing.refunds_for_review)} meta="Needs operator review"/>
            <KpiCard label="Flex credits pool" value={number(snapshot?.billing.flex_remaining)} meta="Existing report balance"/>
          </div>
          <UnavailablePanel title="Refund review queue" columns={['Workspace','Reference','Amount','Reason / Note','Status','Actions']} description="Individual refund records and decisions are not connected. No refund action can be submitted here."/>
          <UnavailablePanel title="Team passes expiring within 7 days" columns={['Workspace','Expires','24h events','Renewal risk']} description={snapshot?`${number(snapshot.billing.team_expiring)} expiring in the verified aggregate; individual rows are not connected.`:'The authorized aggregate is unavailable.'}/>
        </>}
        {view==='support'&&<div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]"><UnavailablePanel title="Support inbox" description={snapshot?`${number(snapshot.support.open)} open and ${number(snapshot.support.urgent)} urgent in the verified aggregate. Open existing ticket controls in the live staff console.`:'Support ticket aggregate unavailable.'} legacy/><UnavailablePanel title="Conversation" description="Ticket threads, claims, replies and resolution are available in the existing authorized console; this new panel does not simulate them." legacy/></div>}
        {view==='incidents'&&<div className="grid gap-4 lg:grid-cols-2"><UnavailablePanel title="Incidents" description="Incident reporting and publication are not connected."/><UnavailablePanel title="Scheduled maintenance" description="Maintenance scheduling is not connected."/></div>}
        {view==='audit'&&<UnavailablePanel title="Operator audit log" columns={['Timestamp','Actor','Category','Action','Target','Reason']} description="The new consolidated audit view is not connected. Existing audited operator actions and history remain in the authorized staff console." legacy/>}
        {view==='system'&&(operations?<OpsSystemSection operations={operations} backupAgeMin={s.backupAgeMin} backupApproaching={s.backupApproaching}/>:<UnavailablePanel title="Service health & backups" description="No authorized health or backup marker has been received."/>)}
      </main>
    </div>
  </div>;
}
