"use client";

import {useEffect, useState} from "react";
import {parseAdvancedAnalytics, type AnalyticsSnapshot, type AnalyticsWindow} from "@/lib/advanced-analytics";
import {AnalyticsReport} from "@/components/dashboard-analytics/analytics-report";

const windows = ["1h","24h","7d","30d","90d"] as const;

export function MainAdvancedAnalytics({projectId}: {projectId: string}) {
  const [window,setWindow] = useState<AnalyticsWindow>("7d");
  const [generation,refresh] = useState(0);
  const [state,setState] = useState<{key:string,data?:AnalyticsSnapshot,message?:string}>();
  const key = JSON.stringify([projectId,window,generation]);
  useEffect(() => {
    const controller=new AbortController();
    const clear=()=>{controller.abort();setState(undefined);};
    const visibility=()=>{if(document.hidden)clear();else refresh(n=>n+1);};
    document.addEventListener("visibilitychange",visibility);
    const run=async()=>{
      if(document.hidden)return;
      try {
        const query=new URLSearchParams({window});
        const response=await fetch("/api/projects/"+projectId+"/advanced-analytics?"+query,{
          credentials:"same-origin",cache:"no-store",signal:AbortSignal.any([controller.signal,AbortSignal.timeout(30000)]),
          headers:{Accept:"application/json"},
        });
        if(controller.signal.aborted)return;
        if(!response.ok) {
          setState({key,message:response.status===403?"Advanced analytics requires current Team eligibility.":response.status===401?"Your session expired. Sign in again.":"Advanced analytics is unavailable; try a shorter range or refresh."});
          return;
        }
        const data=parseAdvancedAnalytics(await response.json(),projectId,window);
        if(!controller.signal.aborted)setState(data?{key,data}:{key,message:"Analytics returned an invalid or out-of-scope response."});
      } catch {
        if(!controller.signal.aborted)setState({key,message:"Advanced analytics is temporarily unavailable."});
      }
    };
    void run();
    return()=>{controller.abort();document.removeEventListener("visibilitychange",visibility);};
  },[projectId,window,generation,key]);
  const current=state?.key===key?state:undefined;
  return <section aria-labelledby="main-advanced-analytics" className="workspace-card">
    <div className="workspace-card-head">
      <div><h2 id="main-advanced-analytics">Advanced delivery analytics</h2>
        <p className="workspace-muted">Measured retained production history. Availability is verified by the service.</p></div>
      <div role="group" aria-label="Advanced analytics time range" className="workspace-actions">
        {windows.map(value=><button type="button" key={value} aria-pressed={window===value}
          className={window===value?"workspace-button":"workspace-button workspace-button-alt"}
          onClick={()=>setWindow(value)}>{value}</button>)}
        <button type="button" className="workspace-button workspace-button-alt" onClick={()=>refresh(n=>n+1)}>Refresh advanced analytics</button>
      </div>
    </div>
    {current?.data?<div className="rounded-xl bg-[#09090b] text-zinc-100 p-3 sm:p-5 min-w-0"><AnalyticsReport snapshot={current.data}/></div>:
      <p role="status" className="workspace-muted">{current?.message??"Loading advanced analytics…"}</p>}
  </section>;
}
