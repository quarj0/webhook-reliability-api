"use client";

import { useEffect, useRef, useState } from "react";

export type DeliveryStreamStatus = "paused" | "connecting" | "live" | "reconnecting" | "stale" | "unavailable" | "denied";

// EventSource is only an invalidation transport; the caller always reads the
// scoped, ordinary delivery-history API. No event bodies or IDs enter SSE.
export function useDeliveryStream(enabled: boolean, projectId: string,
  refresh: (signal: AbortSignal) => Promise<unknown>, onDenied?: () => void): DeliveryStreamStatus {
  const [status,setStatus]=useState<DeliveryStreamStatus>("paused");
  const callback=useRef({refresh,onDenied});
  useEffect(()=>{callback.current={refresh,onDenied};},[refresh,onDenied]);
  useEffect(()=>{
    if(!enabled || !projectId){setStatus("paused");return;}
    const scope=new AbortController();
    let source:EventSource|null=null,timer:ReturnType<typeof setTimeout>|undefined;
    let failures=0,busy=false,pending=false;
    const active=()=>!scope.signal.aborted;
    const close=()=>{source?.close();source=null;};
    const refreshSnapshot=async()=>{
      if(!active())return;
      if(busy){pending=true;return;}
      busy=true;
      try{
        do {
          pending=false;
          try {await callback.current.refresh(scope.signal);if(active()&&source)setStatus("live");}
          catch{if(active()&&source)setStatus("stale");}
        } while(active()&&pending);
      } finally {busy=false;}
    };
    function reconnect(normal=false){
      close();if(!active())return;
      if(normal)failures=0;else failures++;
      if(failures>6){setStatus("unavailable");return;}
      setStatus("reconnecting");
      const delay=normal?750:Math.min(15_000,1000*2**(failures-1))+Math.floor(Math.random()*250);
      timer=setTimeout(connect,delay);
    }
    function connect(){
      if(!active())return;
      setStatus("connecting");
      const current=new EventSource("/api/dashboard/delivery-stream?"+new URLSearchParams({project:projectId}));
      source=current;
      const valid=()=>active()&&source===current;
      current.addEventListener("ready",()=>{if(valid()){failures=0;void refreshSnapshot();}});
      current.addEventListener("invalidate",()=>{if(valid())void refreshSnapshot();});
      current.addEventListener("rotate",()=>{if(valid())reconnect(true);});
      current.addEventListener("unavailable",()=>{if(valid())reconnect();});
      current.addEventListener("denied",()=>{if(valid()){close();scope.abort();callback.current.onDenied?.();setStatus("denied");}});
      current.onerror=()=>{if(valid())reconnect();};
    }
    if(typeof EventSource==="undefined"){setStatus("unavailable");return;}
    connect();
    return()=>{scope.abort();close();if(timer)clearTimeout(timer);};
  },[enabled,projectId]);
  return enabled ? status : "paused";
}

export function deliveryStreamLabel(status: DeliveryStreamStatus): string {
  switch(status){
    case "live":return "Live updates active";
    case "connecting":return "Connecting live updates…";
    case "reconnecting":return "Reconnecting live updates…";
    case "stale":return "Live refresh unavailable";
    case "denied":return "Live access expired or unavailable";
    case "unavailable":return "Live updates unavailable";
    default:return "Live updates paused";
  }
}
