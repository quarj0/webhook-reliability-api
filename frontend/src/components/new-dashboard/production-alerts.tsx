"use client";

import {useEffect, useState} from "react";
import {liveRequest} from "./live-dashboard-api";
import {AlertsSection} from "./alerts-section";
import {type AlertIssue, type MutedAlertIssue} from "@/lib/alert-issue";
import {type RecentAlert} from "@/lib/notification-activity";
import {type ChannelRow} from "@/lib/notification-channels";

type Issue = {id:string; destination:string; code:number; date:string; muted:boolean; path:string};
type Rules = {enabled:boolean; recipient_email?:string};
type Props = {project:string; owner:boolean; endpoints:{id:string; name:string}[]};

export function ProductionAlerts({project,owner,endpoints}:Props) {
  const base = "/api/projects/"+project;
  const root = base+"/alerts";
  const [version,refresh]=useState(0);
  const [busy,setBusy]=useState(false);
  const [notice,setNotice]=useState("");
  const [issues,setIssues]=useState<Issue[]>();
  const [channels,setChannels]=useState<ChannelRow[]>();
  const [failure,setFailure]=useState<Rules>();
  const [recovery,setRecovery]=useState<Rules>();
  useEffect(()=>{
    if(!owner)return;
    const controller=new AbortController();
    const signal=controller.signal;
    const get=(path:string)=>liveRequest(path,{signal:AbortSignal.any([signal,AbortSignal.timeout(8000)])});
    const failed=()=>{if(!signal.aborted)setNotice("Some alert settings could not be refreshed.");};
    get(root+"/channels").then(data=>{if(!signal.aborted)setChannels(data.channels);}).catch(failed);
    get(root).then(data=>{if(!signal.aborted)setFailure(data);}).catch(failed);
    get(base+"/recovery-alerts").then(data=>{if(!signal.aborted)setRecovery(data);}).catch(failed);
    async function loadIssues(){
      const [recent,mutes]=await Promise.all([get(root+"/activity/recent"),get(root+"/issues/mutes")]);
      const grouped=new Map<string,Issue>();
      for(const row of mutes.results as MutedAlertIssue[]){
        const id=row.destination_id+":"+row.http_status;
        grouped.set(id,{id,destination:row.destination_id,code:row.http_status,muted:true,
          date:row.state,path:root+"/issues/mutes/"+row.id});
      }
      const failures:RecentAlert[]=recent.rows.filter((row:RecentAlert)=>row.type==="delivery_failed");
      const details=await Promise.all(failures.map(async row=>{
        try{return await get(root+"/issues/"+row.id) as AlertIssue;}
        catch(error){if((error as {status?:number}).status!==404)failed();return null;}
      }));
      details.forEach((row,index)=>{
        if(!row)return;
        const id=row.destination_id+":"+row.http_status;
        if(!grouped.has(id))grouped.set(id,{id,destination:row.destination_id,code:row.http_status,
          muted:row.state!=="active",date:new Date(failures[index].created_at).toLocaleString(),
          path:root+"/issues/"+row.notification_id});
      });
      if(!signal.aborted)setIssues([...grouped.values()]);
    }
    void loadIssues().catch(failed);
    return ()=>controller.abort();
  },[owner,base,root,version]);

  async function toggle(issue:Issue){
    if(busy)return;
    setBusy(true);
    try{
      await liveRequest(issue.path,issue.path.includes("/mutes/")?{method:"DELETE"}:
        {method:"PATCH",body:JSON.stringify({action:issue.muted?"unmute":"ignore"})});
      setNotice("");
      setIssues(undefined);
      refresh(v=>v+1);
    }catch{setNotice("Could not confirm the issue update.");}
    finally{setBusy(false);}
  }
  if(!owner)return <p className="text-xs text-zinc-400">Only the workspace owner can manage project alerts.</p>;
  const rows=issues?.map(issue=>({...issue,firstSeen:issue.date,status:issue.muted?"Muted":"Active",
    destinationName:endpoints.find(ep=>ep.id===issue.destination)?.name??issue.destination,
    summary:"HTTP "+issue.code+" delivery failure"}))??[];
  const live={root,channels,failure,recovery,busy,toggle,notice,loading:!issues,
    refresh:()=>{setNotice("");refresh(v=>v+1);}};
  return <AlertsSection {...{live,issues:rows,scope:project,activeEnvironment:"Production",
    alertChannels:[],setAlertChannels:undefined,setIssues:undefined,triggerToast:undefined,currentPlanId:""}} />;
}
