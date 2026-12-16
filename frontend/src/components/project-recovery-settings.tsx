"use client";
import {useState,useRef} from "react";
import Link from "next/link";

import { DashboardRecoveryBadge, LiveRecoveryContract, LiveRecoveryUnavailable } from "@/components/dashboard-recovery-policy";
import { parseRecoverySettings, type RecoverySettings } from "@/lib/project-recovery";
export type { RecoverySettings } from "@/lib/project-recovery";

export function ProjectRecoverySettings({projectId,initial,canManage,destinationId,compact = false,active}:{projectId:string;initial:RecoverySettings;canManage:boolean;destinationId?:string;compact?:boolean;active?:boolean}) {
  const [busy,setBusy]=useState(false);
  const [uncertain,setUncertain]=useState(false);
  const [message,setMessage]=useState("");
  const [state,setState]=useState(initial);
  const pending=useRef(false);
  const destinations=state.destinations.filter(row=>!destinationId||row.id===destinationId);
  async function save(enabled:boolean,id?:string) {
    if (pending.current||uncertain||!canManage||!state.included) return;
    if (!id&&!window.confirm((enabled?"Enable":"Disable")+" automatic replay for every existing destination?")) return;
    pending.current=true;setBusy(true);setMessage("");
    try {
      const response=await fetch("/api/projects/"+projectId+"/recovery",{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({enabled,...(id?{destination_id:id}:{})}),signal:AbortSignal.timeout(10000)});
      const data = parseRecoverySettings(await response.json());
      if (!response.ok || !data || (id
        ? !data.destinations.some(row => row.id === id && row.enabled === enabled)
        : data.destinations.some(row => row.enabled !== enabled))) {
        setUncertain(true);setMessage("Change not confirmed. Refresh the settings before trying again.");return;
      }
      setState(data);setMessage(data.available?"Recovery preference saved.":"Preference saved. Automatic execution is not yet available for this project.");
    } catch {setUncertain(true);setMessage("Change not confirmed. Refresh the settings before trying again.");}
    finally {pending.current=false;setBusy(false);}
  }
  if (compact && destinationId) {
    const row = destinations[0];
    return <div className="hs-recovery-inline" aria-busy={busy}>
      <DashboardRecoveryBadge state={state} destinationId={destinationId} active={active}/>
      {row && state.included && canManage && <button role="switch" type="button"
        className="destination-action" aria-checked={row.enabled}
        aria-label={"Automatic replay for " + row.name} disabled={busy || uncertain}
        onClick={() => void save(!row.enabled, row.id)}>{row.enabled ? "On" : "Off"}</button>}
      {message && <small role="status">{message}</small>}
    </div>;
  }
  return <div className="workspace-panels" aria-busy={busy}>
    <p>Automatic replay makes one extra attempt after normal retries have been exhausted and a later delivery to the same receiver succeeds. It preserves the delivery ID and does not consume another event unit.</p>
    {!state.included ? <>
      <LiveRecoveryUnavailable state={state} />
      <p>Automatic replay is included with Flex and Team. <Link href={"/dashboard/projects/"+projectId+"/billing"}>Manage plan</Link></p>
    </> : <>
      <p role="status"><strong>{state.available?"Automatic recovery available":"Automatic recovery execution unavailable"}</strong>{!state.available&&" — you can save preferences for when recovery becomes available."}</p>
      <dl><dt>New destination default</dt><dd>{state.default_enabled?"On":"Off"}</dd><dt>Recovery window</dt><dd>{state.window_hours} hours after terminal failure</dd><dt>Eligible failures</dt><dd>Receiver HTTP 5xx</dd><dt>Additional attempts</dt><dd>{state.max_replays_per_event} per event</dd></dl>
      <LiveRecoveryContract state={state} />
      {canManage&&!destinationId&&<div className="workspace-actions"><button className="workspace-button" disabled={busy||uncertain||!destinations.length} onClick={()=>void save(true)}>Enable all existing destinations</button><button className="workspace-button workspace-button-alt" disabled={busy||uncertain||!destinations.length} onClick={()=>void save(false)}>Disable all existing destinations</button></div>}
      {uncertain&&<button className="workspace-button workspace-button-alt" disabled={busy} onClick={()=>window.location.reload()}>Refresh settings</button>}
      {message&&<p role="status">{message}</p>}
      {destinations.length? <div className="item-list">{destinations.map(row=><div key={row.id} className="workspace-card-head"><div><strong>{row.name}</strong><p className="workspace-muted">{!row.active?"Destination paused":row.effective?"Recovery active":row.enabled?"Preference on":"Preference off"}</p></div><button type="button" role="switch" aria-label={"Automatic replay for "+row.name} aria-checked={row.enabled} disabled={busy||uncertain||!canManage} className="workspace-button workspace-button-alt" onClick={()=>void save(!row.enabled,row.id)}>{row.enabled?"On":"Off"}</button></div>)}</div>:<p>No destinations to configure.</p>}
      {!destinationId&&<Link href={"/dashboard/projects/"+projectId+"/issues"}>Open Issues for manual or bulk replay</Link>}
    </>}
  </div>;
}
