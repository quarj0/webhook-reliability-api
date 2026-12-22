"use client";
import {useEffect,useState} from "react";
import {FailureAlertSettings,type FailureAlertState} from "@/components/failure-alert-settings";
import {NotificationChannelSettings} from "@/components/notification-channel-settings";
import {NotificationActivityCard} from "@/components/notification-activity";
import {MutedAlertIssues} from "@/components/muted-alert-issues";
import {includedAlertLimit} from "@/lib/alert-allowance";
import {legacyFailureEmailSnapshot,parseAlertEntitlements} from "@/lib/alert-rule-policy";
import {parseChannelState} from "@/lib/notification-channel";
import {parseNotificationActivity} from "@/lib/notification-activity";
import {parseMutedAlertPage} from "@/lib/alert-issue";
import {readRecoveryAlerts} from "@/lib/recovery-alerts";
import "./production-alerts.css";

const canonicalUuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

type Snapshot={status:number;data:unknown};
async function get(url:string,signal:AbortSignal):Promise<Snapshot> {
  try {
    const response=await fetch(url,{signal:AbortSignal.any([signal,AbortSignal.timeout(6000)]),cache:"no-store"});
    return {status:response.status,data:response.ok?await response.json():null};
  } catch { return {status:503,data:null}; }
}
function settings(data:unknown):FailureAlertState|null {
  if (!data || typeof data!=="object") return null;
  const row=data as FailureAlertState;
  if (legacyFailureEmailSnapshot(row)) return row;
  const policy=parseAlertEntitlements(row.alert_entitlements);
  return policy && typeof row.enabled==="boolean" && typeof row.recipient_email==="string" &&
    row.recipient_policy==="verified_workspace_owner_only" && row.max_alerts_per_hour===policy.max_alerts_per_hour &&
    includedAlertLimit(row.alerts_per_hour, row.max_alerts_per_hour)!==null &&
    [row.pending_last_24h,row.suppressed_last_24h].every(value=>Number.isSafeInteger(value) && value>=0) ? row : null;
}
export function ProductionAlerts({project,owner}:{project:string;owner:boolean}) {
  const [view,setView]=useState<"settings"|"activity"|"muted">("settings");
  const [retry,setRetry]=useState(0);
  const [data,setData]=useState<{
    base:Snapshot;recovery:Awaited<ReturnType<typeof readRecoveryAlerts>>;
    channel:Snapshot;activity:Snapshot;mutes:Snapshot;
  }|null>(null);
  const allowed=owner && canonicalUuid.test(project);
  useEffect(()=>{
    if (!allowed) return;
    const controller=new AbortController(), root="/api/projects/"+project, path=root+"/alerts";
    const signal=controller.signal;
    void Promise.all([
      get(path,signal),
      fetch(root+"/recovery-alerts",{signal:AbortSignal.any([signal,AbortSignal.timeout(6000)]),cache:"no-store"})
        .then(readRecoveryAlerts).catch(()=>({kind:"unavailable"} as const)),
      get(path+"/channel",signal),get(path+"/activity",signal),get(path+"/issues/mutes",signal),
    ]).then(([base,recovery,channel,activity,mutes])=>{
      if (!signal.aborted) setData({base,recovery,channel,activity,mutes});
    });
    return ()=>controller.abort();
  },[allowed,project,retry]);
  if (!allowed) return <p role="status">Only the workspace owner can configure alerts for an available project.</p>;
  if (!data) return <p role="status">Loading notification settings…</p>;
  const initial=settings(data.base.data), mutes=parseMutedAlertPage(data.mutes.data);
  const activity=parseNotificationActivity(data.activity.data);
  if ([data.base.status, data.activity.status, data.mutes.status].includes(401)) {
    return <p role="status">Sign in again to view project notification settings.</p>;
  }
  return <section className="hookstride-production-alerts min-w-0" aria-label="Production alert settings">
    <nav aria-label="Alert sections" className="workspace-actions">
      {(["settings","activity","muted"] as const).map(id=><button type="button" key={id} className="workspace-button"
        aria-pressed={view===id} onClick={()=>setView(id)}>{{settings:"Settings",activity:"Activity",muted:"Muted issues"}[id]}</button>)}
    </nav>
    <div hidden={view!=="settings"}>{initial ? <FailureAlertSettings projectId={project} initial={initial}
      recoveryKind={data.recovery.kind} initialRecovery={data.recovery.kind==="ready"?data.recovery.state:null}
      channelSettings={data.channel.status!==404 && <NotificationChannelSettings projectId={project} initial={parseChannelState(data.channel.data)} />} />
      : <p role="status">Notification settings unavailable. <button type="button" onClick={()=>setRetry(v=>v+1)}>Retry</button></p>}</div>
    {view==="activity" && (activity ? <NotificationActivityCard projectId={project} initial={activity} />
      : <p role="status">Notification history is unavailable. <button type="button" onClick={()=>setRetry(v=>v+1)}>Retry</button></p>)}
    {view==="muted" && (mutes ? <MutedAlertIssues projectId={project} initial={mutes} /> : <p role="status">Muted issues are unavailable. <button type="button" onClick={()=>setRetry(v=>v+1)}>Retry</button></p>)}
  </section>;
}
