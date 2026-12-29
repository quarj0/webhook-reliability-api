"use client";

import { useEffect, useState } from "react";
import { isDeliveryID } from "@/lib/activity-read";
import { liveEventRecord, liveRequest } from "./live-dashboard-api";

/** Independent, authenticated actionable queue. Never derive it from history. */
export function useLiveDeadLetterQueue(enabled: boolean, scope: string, project: string,
  nav: string, resourceRevision: number) {
  const visible = enabled && !!scope && !!project && (nav === "overview" || nav === "dlq");
  const pageScope=JSON.stringify([scope,project]);
  const [position, setPosition] = useState({scope:"",page:1});
  const page = nav === "dlq" && position.scope === pageScope ? position.page : 1;
  const [revision, setRevision] = useState(0);
  const [snapshot, setSnapshot] = useState<{
    key:string; count:number|null; events:ReturnType<typeof liveEventRecord>[];
    hasNext:boolean;hasPrevious:boolean;error:boolean;denied:boolean;
  } | null>(null);
  const requestIdentity = visible ? JSON.stringify([scope,project,nav,page,resourceRevision,revision]) : "";
  // Never revive an earlier receipt when returning to an identical scope or
  // page after a mode/navigation/project change. The generation changes before
  // rendering, so stale concurrent callbacks cannot make new actions ready.
  const [request,setRequest]=useState({identity:requestIdentity,generation:0});
  if(request.identity!==requestIdentity)setRequest({identity:requestIdentity,generation:request.generation+1});
  const key = requestIdentity && request.identity===requestIdentity ?
    JSON.stringify([requestIdentity,request.generation]) : "";
  useEffect(() => {
    if (!visible) return;
    const refresh = () => { if (!document.hidden) setRevision(v => v+1); };
    const timer = window.setInterval(refresh,30_000);
    document.addEventListener("visibilitychange",refresh);
    return () => { window.clearInterval(timer);document.removeEventListener("visibilitychange",refresh); };
  }, [visible]);
  useEffect(() => {
    if (!key) return;
    const controller = new AbortController();
    const pageHidden = () => { controller.abort();setSnapshot(null); };
    const restored = (event: PageTransitionEvent) => { if (event.persisted) window.location.reload(); };
    window.addEventListener("pagehide",pageHidden);
    window.addEventListener("pageshow",restored);
    const path="/api/dashboard/live?"+new URLSearchParams({
      section:"dead-letter",project,queue:"dead-letter",page:String(page),
    });
    liveRequest(path,{signal:AbortSignal.any([controller.signal,AbortSignal.timeout(8000)])}).then(data => {
      if(controller.signal.aborted)return;
      if(data?.queue!=="dead-letter"||data.project!==project||data.page!==page||
        !Number.isSafeInteger(data.count)||data.count<0||!Array.isArray(data.results)||data.results.length>25||
        (page>1&&(page-1)*25>=data.count)||data.results.length!==Math.min(25,Math.max(0,data.count-(page-1)*25))||
        data.hasNext!==(data.count>(page-1)*25+data.results.length)||data.hasPrevious!==(page>1)||
        !data.results.every((item:{id:unknown;status:unknown;transport:unknown})=>
          item && isDeliveryID(item.id) && item.status==="failed" && item.transport==="http")||
        new Set(data.results.map((item:{id:string})=>item.id)).size!==data.results.length)
        throw Error("Actionable queue receipt unavailable.");
      setSnapshot({key,count:data.count,events:data.results.map((item:unknown)=>liveEventRecord(item,undefined)),hasNext:data.hasNext,
        hasPrevious:data.hasPrevious,error:false,denied:false});
    }).catch(error => {
      if(controller.signal.aborted)return;
      const denied=[401,403,404,410].includes(error?.status);
      setSnapshot({key,count:null,events:[],hasNext:false,hasPrevious:false,error:true,denied});
      if(error?.status===401)window.location.replace("/login");
    });
    return () => {
      controller.abort();window.removeEventListener("pagehide",pageHidden);window.removeEventListener("pageshow",restored);
    };
  }, [key, project, page]);
  const matched=key && snapshot?.key===key ? snapshot : null;
  return {
    count:matched?.count??null,events:matched?.events??[],page,
    hasNext:matched?.hasNext===true,hasPrevious:matched?.hasPrevious===true,
    phase: !matched ? "loading" : matched.error ? "unavailable" : "ready",
    denied:matched?.denied===true,
    setPage:(value:number)=>{
      if(nav==="dlq" && Number.isSafeInteger(value) && value>=1 && value<=999999)
        setPosition({scope:pageScope,page:value});
    },
    refresh:()=>setRevision(v=>v+1),
  };
}
