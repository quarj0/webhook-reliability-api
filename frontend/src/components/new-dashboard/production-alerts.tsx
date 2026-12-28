"use client";

import {useEffect, useRef, useState} from "react";
import {liveRequest} from "./live-dashboard-api";
import {DashboardDate} from "../dashboard-date";
import {AlertsSection} from "./alerts-section";
import {type AlertIssue, type MutedAlertIssue} from "@/lib/alert-issue";
import {type NotificationActivity, type RecentAlert} from "@/lib/notification-activity";
import {type ChannelRow} from "@/lib/notification-channels";

type Issue = {id:string; destination:string; code:number; date:string; muted:boolean; path:string};
type Rules = {enabled:boolean; recipient_email?:string; alerts_per_hour?:number; max_alerts_per_hour?:number;
  paid_alerts_enabled?:boolean; notification_credits?:{paid_admission_available:boolean};
  workspace_notification_budget?:{hour_reserved:number; hour_limit:number|null; month_reserved:number; month_limit:number|null}};
type Props = {project:string; owner:boolean; endpoints:{id:string; name:string}[]};

export function ProductionAlerts({project,owner,endpoints}:Props) {
  const base = "/api/projects/"+project;
  const root = base+"/alerts";
  const [version,refresh]=useState(0);
  const [pendingPaths,setPendingPaths]=useState<ReadonlySet<string>>(()=>new Set());
  const pendingLock=useRef(new Set<string>());
  const [settingsWrite,setSettingsWrite]=useState<null|"limit"|"paid">(null);
  const settingsLock=useRef(false);
  const [notice,setNotice]=useState("");
  const [issues,setIssues]=useState<Issue[]>();
  const [channels,setChannels]=useState<ChannelRow[]>();
  const [failure,setFailure]=useState<Rules>();
  const [recovery,setRecovery]=useState<Rules>();
  const [activity,setActivity]=useState<NotificationActivity>();
  const [recentRows,setRecentRows]=useState<RecentAlert[]>();
  const [openFailure,setOpenFailure]=useState<string|null>(null);
  const [openIssue,setOpenIssue]=useState<AlertIssue|null>(null);
  const [issueError,setIssueError]=useState(false);
  const [cursor,setCursor]=useState<number|null>(null);
  const [before,setBefore]=useState<number[]>([]);
  useEffect(()=>{
    if(!owner)return;
    const controller=new AbortController();
    const signal=controller.signal;
    const get=(path:string)=>liveRequest(path,{signal:AbortSignal.any([signal,AbortSignal.timeout(8000)])});
    const failed=()=>{if(!signal.aborted)setNotice("Some alert settings could not be refreshed.");};
    get(root+"/activity").then(data=>{if(!signal.aborted)setActivity(data);}).catch(failed);
    get(root+"/channels").then(data=>{if(!signal.aborted)setChannels(data.channels);}).catch(failed);
    get(root).then(data=>{if(!signal.aborted)setFailure(data);}).catch(failed);
    get(base+"/recovery-alerts").then(data=>{if(!signal.aborted)setRecovery(data);}).catch(error=>{
      if(signal.aborted)return;
      setRecovery(undefined);
      // Recovery is a separate plan capability. A 404 is expected on Free.
      if(error.status!==404)setNotice("Recovery preferences could not be refreshed.");
    });
    async function loadIssues(){
      const [,mutes]=await Promise.all([
        get(root+"/activity/recent").then(data=>{
          if(!signal.aborted)setRecentRows(data.rows);
          return data;
        }),
        get(root+"/issues/mutes"+(before.length?"?before="+before.at(-1):"")),
      ]);
      const grouped=new Map<string,Issue>();
      for(const row of mutes.results as MutedAlertIssue[]){
        const id=row.destination_id+":"+row.http_status;
        grouped.set(id,{id,destination:row.destination_id,code:row.http_status,muted:true,
          date:row.state,path:root+"/issues/mutes/"+row.id});
      }
      if (!signal.aborted) {
        setCursor(mutes.next_before ?? null);
        setIssues([...grouped.values()]);
        setIssueError(false);
      }
    }
    void loadIssues().catch(()=>{if(!signal.aborted)setIssueError(true);});
    return ()=>controller.abort();
  },[owner,base,root,version,before]);

  async function toggle(issue:Issue, action?: "snooze_1h"|"snooze_24h"){
    if(pendingLock.current.has(issue.path))return;
    pendingLock.current.add(issue.path);
    setPendingPaths(new Set(pendingLock.current));
    try{
      await liveRequest(issue.path,issue.path.includes("/mutes/")?{method:"DELETE"}:
        {method:"PATCH",body:JSON.stringify({action:action??(issue.muted?"unmute":"ignore")})});
      setNotice("");
      setIssues(undefined);
      refresh(v=>v+1);
    }catch{setNotice("Could not confirm the issue update.");}
    finally{
      pendingLock.current.delete(issue.path);
      setPendingPaths(new Set(pendingLock.current));
    }
  }
  async function loadFailure(row: RecentAlert) {
    if (row.type !== "delivery_failed") return;
    setOpenFailure(row.id);
    setOpenIssue(null);
    try {
      const detail = await liveRequest(root + "/issues/" + row.id) as AlertIssue;
      setOpenIssue(detail);
      setIssues(current => {
        const id = detail.destination_id + ":" + detail.http_status;
        const next = new Map((current ?? []).map(issue => [issue.id, issue]));
        if (!next.has(id)) next.set(id, {
          id, destination: detail.destination_id, code: detail.http_status,
          muted: detail.state !== "active", date: new Date(row.created_at).toLocaleString(),
          path: root + "/issues/" + detail.notification_id,
        });
        return [...next.values()];
      });
    } catch {
      setNotice("Could not load that failure.");
    }
  }
  if (!owner) return <p className="text-xs text-zinc-400">Only the workspace owner can manage project alerts.</p>;
  const rows=issues?.map(issue=>({...issue,firstSeen:issue.date,status:issue.muted?"Muted":"Active",
    destinationName:endpoints.find(ep=>ep.id===issue.destination)?.name??issue.destination,
    summary:"HTTP "+issue.code+" delivery failure"}))??[];
  const live={root,channels,failure,recovery,pendingPaths,toggle,notice,issueError,loading:!issues&&!issueError,
    refresh:()=>{setNotice("");refresh(v=>v+1);}};
  const budget=failure?.workspace_notification_budget;
  async function update(change:Partial<Rules>){
    if(settingsLock.current)return;
    const kind:"limit"|"paid"="paid_alerts_enabled" in change?"paid":"limit";
    if(change.paid_alerts_enabled && !window.confirm("Use paid notification credits when the included allowance runs out?"))return;
    settingsLock.current=true;
    setSettingsWrite(kind);
    try{
      const saved=await liveRequest(root,{method:"PATCH",body:JSON.stringify(change)});
      setFailure(old=>old&&({...old,...saved}));
      setNotice("");
      refresh(v=>v+1);
    }catch{setNotice("Could not confirm the alert setting. Refresh before trying again.");}
    finally{settingsLock.current=false;setSettingsWrite(null);}
  }
  return <div className="space-y-6"><AlertsSection {...{live,issues:rows,scope:project,activeEnvironment:"Production",
    alertChannels:[],setAlertChannels:undefined,setIssues:undefined,triggerToast:undefined,currentPlanId:""}} />
    {(before.length>0||cursor!==null)&&<div className="flex gap-4 text-xs text-indigo-300">
      <button disabled={!issues||!before.length} onClick={()=>{setIssues(undefined);setBefore(before.slice(0,-1));}}>Previous mutes</button>
      <button disabled={!issues||cursor===null} onClick={()=>{if(cursor!==null){setIssues(undefined);setBefore([...before,cursor]);}}}>Older mutes</button>
    </div>}
    {recentRows && recentRows.length>0 && <section className="bg-[#111113] rounded-xl border border-zinc-800 overflow-hidden">
      <h2 className="p-4 text-sm font-semibold border-b border-zinc-800">Recent notifications</h2>
      <div className="divide-y divide-zinc-800 max-h-64 overflow-auto">
        {recentRows.map(row=><div key={row.id} className="p-4 text-xs">
          <div className="flex flex-wrap items-center gap-3">
          <span className="capitalize font-medium">{row.type.replaceAll("_"," ")}</span>
          <span className="capitalize text-zinc-400">{row.channel??"—"}</span>
          <span className="ml-auto text-zinc-400"><DashboardDate value={row.sent_at??row.created_at}/></span>
          <span className={"rounded px-2 py-1 capitalize font-mono "+(row.status==="sent"?"text-emerald-400 bg-emerald-500/10":row.status==="exhausted"?"text-rose-400 bg-rose-500/10":"text-zinc-300 bg-zinc-800")}>{row.status}</span>
          {row.type==="delivery_failed" && <button type="button" className="text-indigo-300" onClick={()=>void loadFailure(row)}>Details</button>}
          </div>
          {openFailure===row.id && <p className="mt-2 text-zinc-400">{openIssue ? "HTTP " + openIssue.http_status + " · " + openIssue.state : "Loading this failure…"}</p>}
        </div>)}
      </div>
    </section>}
    <section className="bg-[#111113] rounded-xl border border-zinc-800 overflow-hidden text-xs">
      <h2 className="p-4 text-sm font-semibold border-b border-zinc-800">Notification activity and limits</h2>
      <div className="p-4 space-y-3">
      {activity?.totals&&<>
        <p className="text-zinc-400">Last 24 hours · Delivery notifications only. Test emails are excluded.</p>
        <dl className="grid grid-cols-2 sm:grid-cols-5 gap-2">{Object.entries(activity.totals).map(([key,n])=>
          <div key={key} className="rounded-lg bg-[#09090b] border border-zinc-800 p-3"><dt className="capitalize text-zinc-400">{key}</dt><dd className="mt-1 font-mono text-base">{n}</dd></div>)}</dl>
      </>}
      {budget&&<p>Workspace reservations · Hour {budget.hour_reserved} / {budget.hour_limit??"unlimited"} · Month {budget.month_reserved} / {budget.month_limit??"unlimited"}</p>}
      {failure?.alerts_per_hour&&failure.max_alerts_per_hour&&<label>Included alerts per hour <select className="bg-zinc-900 border border-zinc-800 rounded p-2" disabled={settingsWrite!==null} value={failure.alerts_per_hour} onChange={e=>void update({alerts_per_hour:Number(e.target.value)})}>
        {Array.from({length:failure.max_alerts_per_hour},(_,i)=><option key={i}>{i+1}</option>)}
      </select></label>}
      {(failure?.paid_alerts_enabled||failure?.notification_credits?.paid_admission_available)&&<button disabled={settingsWrite!==null} className="block text-indigo-300" onClick={()=>void update({paid_alerts_enabled:!failure?.paid_alerts_enabled})}>{failure?.paid_alerts_enabled?"Pause":"Enable"} paid notification overflow</button>}
      <button className="block text-indigo-300" onClick={live.refresh}>Refresh activity</button>
      </div>
    </section>
  </div>;
}
