"use client";
import { DashboardDate, formatDashboardDate } from "../dashboard-date";

import {useEffect,useRef,useState,type FormEvent,type ReactNode} from "react";
import {inventory as readInventory,eventResult,receipt as readReceipt,resource as readResource,record,recoveryPolicy,recoveryResult,type Inventory,type Kind,type Resource,type Receipt,type Preview,type Outcome,type RecoveryPolicy,type RecoveryKind} from "@/lib/testing-resources";
import {liveRequest} from "./live-dashboard-api";
import {PlanUpgradeNotice,PlanUpgradeProvider} from "./plan-upgrade";
import {useTestingStudioDraft} from "./use-testing-studio-draft";
import {parseTestingPending,testingDraftFingerprint,testingDraftScope,type TestingPending,type TestingConfiguration} from "@/lib/studio-draft";

const api="/api/dashboard/testing/resources";
const card="rounded-xl bg-[#111113] border border-zinc-800/90 p-4 sm:p-5 space-y-3";
const input="w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-xs text-zinc-100";
const button="rounded-lg border border-zinc-700 px-3 py-2 text-xs disabled:opacity-50";
const primary="rounded-lg bg-indigo-600 px-3 py-2 text-xs font-medium disabled:opacity-50";
const title:Record<Kind,string>={sources:"Inbound Sources",destinations:"Destinations",routes:"Routing & Transforms",keys:"Scoped Testing API Keys"};
type Scope={workspace:string;project:string};

function unauthorized(error:unknown){
  if(error&&typeof error==="object"&&"status" in error&&error.status===401){
    // Full navigation discards any credential/retry state before sign-in.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign("/login");return true;
  }return false;
}
function query(scope:Scope,section:"resources"|"events",after?:string){return api+"?"+new URLSearchParams({workspace:scope.workspace,project:scope.project,section,...(after?{after}:{})});}
function mutate(scope:Scope,body:Record<string,unknown>){return liveRequest(api,{method:"POST",body:JSON.stringify({workspace_id:scope.workspace,project_id:scope.project,...body})});}
function labelFor(row:Resource,kind:Kind,inv:Inventory){
  if(kind!=="routes")return row.name??"Testing resource";
  return `${inv.sources.find(s=>s.id===row.source_id)?.name??"Source"} → ${inv.destinations.find(d=>d.id===row.destination_id)?.name??"Receiver"} · ${row.event_pattern}`;
}
type Fields=Record<string,string|boolean>;
function initial(kind:Kind,inv:Inventory,row?:Resource):Fields{
  if(kind==="sources")return {name:row?.name??"",provider:row?.provider??inv.providers[0]??"",is_active:row?.is_active??true};
  if(kind==="destinations")return {name:row?.name??"",url:row?.url??"",signing_protocol:row?.signing_protocol??"legacy",is_active:row?.is_active??true};
  if(kind==="routes")return {source_id:row?.source_id??inv.sources[0]?.id??"",destination_id:row?.destination_id??inv.destinations[0]?.id??"",event_pattern:row?.event_pattern??"*",conditions:JSON.stringify(row?.conditions??{},null,2),payload_format:row?.payload_format??"envelope",field_map:JSON.stringify(row?.field_map??{},null,2),is_active:row?.is_active??true};
  return {name:"",expires_days:"90",read:false,write:true};
}
function payload(kind:Kind,fields:Fields,inv:Inventory,row?:Resource){
  if(kind==="routes"){
    const conditions=JSON.parse(String(fields.conditions));
    const fieldMap=fields.payload_format==="mapped"?JSON.parse(String(fields.field_map)):{};
    const plain=fields.event_pattern==="*"&&record(conditions)&&!Object.keys(conditions).length&&
      fields.payload_format==="envelope"&&record(fieldMap)&&!Object.keys(fieldMap).length;
    const defaultForwarding=plain&&(row
      ? row.is_source_default===true&&row.source_id===fields.source_id&&row.destination_id===fields.destination_id
      : !inv.routes.some(route=>route.source_id===fields.source_id&&route.is_source_default));
    return {...fields,conditions,field_map:fieldMap,...(inv.connection_count_policy
      ? {source_default:defaultForwarding}: {})};
  }
  if(kind==="keys")return {name:fields.name,expires_days:Number(fields.expires_days),scopes:[...(fields.read?["events:read"]:[]),...(fields.write?["events:write"]:[])]};
  return fields;
}
function ResourcePanel({scope,kind,inv,refresh}:{scope:Scope;kind:Kind;inv:Inventory;refresh:()=>void}){
  const [editing,setEditing]=useState<Resource|null>(null);
  const [fields,setFields]=useState<Fields>(()=>initial(kind,inv));
  const [busy,setBusy]=useState(false);
  const [notice,setNotice]=useState("");
  const [secret,setSecret]=useState("");
  const [confirm,setConfirm]=useState<{row:Resource;action:"delete"|"rotate"}|null>(null);
  const [rotateProtocol,setRotateProtocol]=useState<"legacy"|"standard">("legacy");
  const pending=useRef(false),alive=useRef(true);
  const canManage=kind==="keys"?inv.can_manage_keys:inv.can_manage;
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
  const set=(field:string,value:string|boolean)=>setFields(previous=>({...previous,[field]:value}));
  async function change(action:"create"|"edit"|"delete"|"rotate",values:Record<string,unknown>,row?:Resource){
    if(!canManage||pending.current||secret)return;
    pending.current=true;setBusy(true);setNotice("");
    try{
      const response=await mutate(scope,{action,kind,...(row?{id:row.id}:{}),fields:values});
      if(!alive.current)return;
      if(action==="delete"){
        if(kind==="keys"&&row&&!row.revoked_at){
          const revoked=readResource(response?.resource,scope.project,kind);
          if(!revoked||revoked.id!==row.id||!revoked.revoked_at)throw Error("Invalid revoke confirmation");
        }else if(response!==null)throw Error("Invalid delete confirmation");
      }else{
        const confirmed=readResource(response?.resource,scope.project,kind);
        const replacement=action==="rotate"&&kind==="keys";
        if(!confirmed||row&&(replacement?confirmed.id===row.id:confirmed.id!==row.id))throw Error("Invalid resource confirmation");
        if((kind==="keys"||kind==="destinations")&&(action==="create"||action==="rotate")&&typeof response?.secret!=="string")throw Error("Missing one-time secret");
      }
      if(typeof response?.secret==="string")setSecret(response.secret);
      setEditing(null);setFields(initial(kind,inv));setConfirm(null);refresh();
      setNotice("Testing resource change confirmed. No live configuration changed.");
    }catch(error){if(alive.current&&!unauthorized(error))setNotice("Testing resource change could not be confirmed. Refresh before retrying.");}
    finally{pending.current=false;if(alive.current)setBusy(false);}
  }
  function submit(event:FormEvent){event.preventDefault();try{void change(editing?"edit":"create",payload(kind,fields,inv,editing??undefined),editing??undefined);}catch{setNotice("Provide valid JSON conditions and field mappings.");}}
  const toggle=(row:Resource)=>void change("edit",payload(kind,{...initial(kind,inv,row),is_active:!row.is_active},inv,row),row);
  const text=(field:string,label:string,type="text")=><label className="block space-y-1 text-xs text-zinc-400">{label}<input required type={type} className={input} value={String(fields[field]??"")} onChange={e=>set(field,e.target.value)} disabled={busy||!!secret}/></label>;
  const select=(field:string,label:string,options:{id:string;label:string}[])=><label className="block space-y-1 text-xs text-zinc-400">{label}<select required className={input} value={String(fields[field]??"")} onChange={e=>set(field,e.target.value)} disabled={busy||!!secret}>{options.map(option=><option key={option.id} value={option.id}>{option.label}</option>)}</select></label>;
  return <section className={card} aria-label={"Testing "+title[kind]}>
    <h2 className="text-sm font-semibold">{title[kind]} · Testing</h2>
    <p className="text-xs text-zinc-400">Persisted in this Testing project only. No live network delivery or provider verification.</p>
    {inv[kind].length===0&&<p className="text-xs text-zinc-400">No Testing {kind} configured.</p>}
    <div className="grid gap-3 sm:grid-cols-2">{inv[kind].map(row=><div className={card} key={row.id}>
      <h3 className="font-medium text-sm">{labelFor(row,kind,inv)}</h3>
      {kind==="sources"&&<p className="text-xs text-zinc-400">{row.provider} · Simulation only</p>}
      {kind==="destinations"&&<p className="text-xs break-all text-zinc-400">{row.url} · {row.signing_protocol==="standard"?"Standard Webhooks":"HMAC"}</p>}
      {kind==="routes"&&<p className="text-xs text-zinc-400">{row.payload_format} · {row.is_source_default?"Default forwarding":row.conditions&&Object.keys(row.conditions).length?"Conditional":"Unconditional"}</p>}
      {kind==="keys"?<><p className="font-mono text-xs text-zinc-400">{row.masked_key}</p><p className="text-xs">{row.scopes?.join(", ")} · {row.revoked_at?"Revoked":new Date(row.expires_at??0)<=new Date()?"Expired":"Active"}</p></>:<p className="text-xs">{row.is_active?"Active":"Paused"}</p>}
      {canManage&&<div className="flex flex-wrap gap-2">
        {kind!=="keys"&&<><button className={button} disabled={busy||!!secret} onClick={()=>{setEditing(row);setFields(initial(kind,inv,row));}}>Edit {labelFor(row,kind,inv)}</button><button className={button} disabled={busy||!!secret} onClick={()=>toggle(row)}>{row.is_active?"Pause":"Resume"}</button></>}
        {(kind==="destinations"||kind==="keys"&&!row.revoked_at)&&<button className={button} disabled={busy||!!secret} onClick={()=>{setRotateProtocol(row.signing_protocol??"legacy");setConfirm({row,action:"rotate"});}}>Rotate {kind==="keys"?"key":"signing secret"}</button>}
        <button className={button} disabled={busy||!!secret} onClick={()=>setConfirm({row,action:"delete"})}>{kind==="keys"&&!row.revoked_at?"Revoke":"Delete"} {labelFor(row,kind,inv)}</button>
      </div>}
    </div>)}</div>
    {confirm&&<div className={card} role="dialog" aria-label="Confirm Testing resource change">
      <p className="text-xs">Confirm {confirm.action==="rotate"?"rotation":"removal"} of {labelFor(confirm.row,kind,inv)} in Testing only. {kind==="sources"||kind==="destinations"?"Deleting a resource removes its saved Testing routes; historical simulation metadata remains.":""}</p>
      {confirm.action==="rotate"&&kind==="destinations"&&<label className="block text-xs">Signing protocol<select className={input} value={rotateProtocol} onChange={e=>setRotateProtocol(e.target.value as "legacy"|"standard")}><option value="legacy">HMAC</option><option value="standard">Standard Webhooks</option></select></label>}
      <button type="button" className={button} onClick={()=>setConfirm(null)}>Cancel</button>{" "}
      <button type="button" className={primary} disabled={busy||!!secret} onClick={()=>void change(confirm.action,{confirm_id:confirm.row.id,...(confirm.action==="rotate"&&kind==="destinations"?{signing_protocol:rotateProtocol}:{})},confirm.row)}>Confirm</button>
    </div>}
    {canManage&&<form onSubmit={submit} className="space-y-3 max-w-xl">
      {kind==="routes"&&inv.connection_count_policy&&!editing&&<p className="text-xs text-zinc-400">A source’s first unfiltered envelope path uses default forwarding, not a custom routing rule. Testing never sends live traffic.</p>}
      {kind!=="routes"&&text("name",kind==="keys"?"Key name":"Resource name")}
      {kind==="sources"&&select("provider","Provider",inv.providers.map(id=>({id,label:id})))}
      {kind==="destinations"&&<>{text("url","Receiver URL","url")}{editing?<p className="text-xs text-zinc-400">Signing protocol: {editing.signing_protocol}. Rotate to replace the secret.</p>:select("signing_protocol","Signing protocol",[{id:"legacy",label:"HMAC"},{id:"standard",label:"Standard Webhooks"}])}</>}
      {kind==="routes"&&<>
        {select("source_id","Testing source",inv.sources.map(s=>({id:s.id,label:s.name??s.id})))}
        {select("destination_id","Testing destination",inv.destinations.map(d=>({id:d.id,label:d.name??d.id})))}
        {text("event_pattern","Event type or trailing wildcard")}
        <label className="block text-xs text-zinc-400 space-y-1">Advanced conditions JSON (optional)
          <textarea rows={4} className={input+" font-mono"} value={String(fields.conditions)} onChange={e=>set("conditions",e.target.value)} disabled={busy||!!secret}/>
        </label>
        <p className="text-xs text-zinc-500">Example: {'{"mode":"all","rules":[{"path":"paid","op":"eq","value":true}]}'}</p>
        {select("payload_format","Transformation",[{id:"envelope",label:"Envelope"},{id:"raw",label:"Raw payload"},{id:"mapped",label:"Field mapping"}])}
        {fields.payload_format==="mapped"&&<label className="block text-xs text-zinc-400 space-y-1">Field mapping JSON<textarea rows={4} className={input+" font-mono"} value={String(fields.field_map)} onChange={e=>set("field_map",e.target.value)}/></label>}
      </>}
      {kind==="keys"&&<>{text("expires_days","Expires in days","number")}<fieldset className="flex gap-3 text-xs">
        <legend>Testing permissions</legend><label><input type="checkbox" checked={Boolean(fields.write)} onChange={e=>set("write",e.target.checked)}/> Send simulations</label>
        <label><input type="checkbox" checked={Boolean(fields.read)} onChange={e=>set("read",e.target.checked)}/> Read simulation history</label>
      </fieldset></>}
      <button className={primary} type="submit" disabled={busy||!!secret||(kind==="routes"&&(!inv.sources.length||!inv.destinations.length))}>{editing?"Save Testing resource":`Create Testing ${kind==="keys"?"API key":kind.slice(0,-1)}`}</button>
      {editing&&<button type="button" className={button+" ml-2"} onClick={()=>{setEditing(null);setFields(initial(kind,inv));}}>Cancel</button>}
    </form>}
    {secret&&<div className={card} role="dialog" aria-label="One-time Testing secret">
      <p className="text-xs">Copy this Testing-only credential now. It will never be revealed again.</p>
      <code className="break-all text-xs">{secret}</code>
      <div className="flex gap-2"><button type="button" className={button} onClick={()=>void navigator.clipboard.writeText(secret).catch(()=>setNotice("Clipboard unavailable; copy manually."))}>Copy</button>
      <button type="button" className={button} onClick={()=>setSecret("")}>Done</button></div>
    </div>}
    {notice&&<p role="status" className="text-xs text-zinc-300">{notice}</p>}
  </section>;
}

function RecoveryPanel({scope,outcome,receipt,policy,rows,refresh}:{scope:Scope;outcome:Outcome;receipt:Receipt;policy:RecoveryPolicy;rows:Receipt[];refresh:()=>void}){
  const state=outcome.recovery!;
  const storage="hookstride.dashboard.testing.pending-recovery."+scope.workspace+"."+scope.project+"."+outcome.id;
  const [kind,setKind]=useState<RecoveryKind>(state.status==="simulated_retrying"?"retry":"manual");
  const [status,setStatus]=useState(200),[evidence,setEvidence]=useState("");
  const [busy,setBusy]=useState(false),[notice,setNotice]=useState("");
  const requestId=useRef(""),pending=useRef(false),alive=useRef(true);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
  const autoUsed=receipt.deliveries.flatMap(d=>d.recovery?.attempts??[]).filter(a=>a.kind.startsWith("auto_")).length;
  const last=state.attempts.at(-1)?.submitted_at??receipt.submitted_at;
  const proofs=rows.filter(r=>r.id!==receipt.id&&Date.parse(r.submitted_at)>Date.parse(last))
    .flatMap(r=>r.deliveries.filter(d=>d.destination_id===outcome.destination_id&&d.http_status<300&&
      (d.recovery?.status??d.status)==="simulated_delivered").map(d=>({id:d.id,when:r.submitted_at})));
  const actions:{kind:RecoveryKind;label:string}[]=[];
  if(state.status==="simulated_retrying")actions.push({kind:"retry",label:"Simulate next retry"});
  if(state.status==="simulated_failed"){
    if(state.manual_count<policy.max_manual)actions.push({kind:"manual",label:"Rehearse manual replay"});
    if(autoUsed<policy.max_auto_per_event&&policy.auto_triggers.includes("successful_delivery")&&proofs.length)
      actions.push({kind:"auto_recovery",label:"Rehearse automatic recovery"});
    if(autoUsed<policy.max_auto_per_event&&policy.auto_triggers.includes("scheduled_sweeps"))
      actions.push({kind:"auto_sweep",label:"Rehearse scheduled sweep"});
  }
  const selected=actions.find(a=>a.kind===kind)?.kind??actions[0]?.kind;
  async function run(event:FormEvent){
    event.preventDefault();if(!selected||pending.current||Date.parse(receipt.expires_at)<=Date.now())return;
    pending.current=true;setBusy(true);setNotice("");
    if(!requestId.current){try{requestId.current=sessionStorage.getItem(storage)??"";}catch{}requestId.current||=crypto.randomUUID();try{sessionStorage.setItem(storage,requestId.current);}catch{}}
    try{
      const response=await mutate(scope,{action:"recover",id:outcome.id,fields:{kind:selected,request_id:requestId.current,http_status:status,...(selected==="auto_recovery"?{recovery_evidence:evidence}:{})}});
      const result=recoveryResult(response,scope.project,outcome.id);
      if(!result||result.expires_at!==receipt.expires_at)throw Error("Unconfirmed");
      if(!alive.current)return;
      requestId.current="";try{sessionStorage.removeItem(storage);}catch{}
      setNotice("Rehearsal recorded. No payload was resent and no network delivery took place.");refresh();
    }catch(error){if(alive.current&&!unauthorized(error))setNotice("Rehearsal unconfirmed. Retry the same request or explicitly start a new rehearsal.");}
    finally{pending.current=false;if(alive.current)setBusy(false);}
  }
  return <div className="space-y-2 border-t border-zinc-800 pt-2">
    <p className="text-xs">Latest simulated outcome: {state.status.replace("simulated_","")} · HTTP {state.latest_http_status}</p>
    <p className="text-xs text-zinc-400">Retries {state.retry_count}/{policy.max_retries} · manual rehearsals {state.manual_count}/{policy.max_manual} · automatic rehearsals {autoUsed}/{policy.max_auto_per_event} per event.</p>
    {state.attempts.map(attempt=><p key={attempt.id} className="text-xs text-zinc-400">{attempt.kind.replace("_"," ")} · HTTP {attempt.http_status} · <DashboardDate value={attempt.submitted_at}/></p>)}
    {selected&&<form className="space-y-2" onSubmit={run}>
      <label className="block text-xs">Recovery rehearsal<select className={input} value={selected} onChange={e=>setKind(e.target.value as RecoveryKind)} disabled={busy}>{actions.map(a=><option key={a.kind} value={a.kind}>{a.label}</option>)}</select></label>
      {selected==="auto_recovery"&&<label className="block text-xs">Later successful simulated delivery<select required className={input} value={evidence} onChange={e=>setEvidence(e.target.value)} disabled={busy}><option value="">Select proof</option>{proofs.map(p=><option key={p.id} value={p.id}>{formatDashboardDate(p.when)} · {p.id}</option>)}</select></label>}
      <label className="block text-xs">Synthetic HTTP response<select className={input} value={status} onChange={e=>setStatus(Number(e.target.value))} disabled={busy}>{[200,202,400,401,429,500,503].map(code=><option key={code} value={code}>HTTP {code}</option>)}</select></label>
      <button className={button} type="submit" disabled={busy}>Record rehearsal</button>{" "}
      <button className={button} type="button" disabled={busy} onClick={()=>{requestId.current="";try{sessionStorage.removeItem(storage);}catch{}setNotice("New rehearsal request selected.");}}>Start new rehearsal</button>
    </form>}
    {notice&&<p role="status" className="text-xs">{notice}</p>}
  </div>;
}

function TestingStudioForm({scope,actor,inv,busy,onRun,onReset}:{
  scope:Scope;actor:string;inv:Inventory;busy:boolean;
  onRun:(draft:TestingConfiguration,save:()=>Promise<void>)=>Promise<void>;onReset:()=>void;
}){
  const sources=inv.sources.filter(row=>row.is_active),destinations=inv.destinations.filter(row=>row.is_active);
  const [initial]=useState<TestingConfiguration>({mode:"source",target:sources[0]?.id??"",
    event_type:"test.event",payload_json:"{}",http_status:200});
  const preference=useTestingStudioDraft(actor,scope.workspace,scope.project,initial,
    sources.map(row=>row.id),destinations.map(row=>row.id));
  const {mode,target,event_type:eventType,payload_json:data,http_status:httpStatus}=preference.draft;
  const targets=mode==="source"?sources:destinations;
  return <form className="space-y-3" onSubmit={e=>{e.preventDefault();void onRun(preference.draft,()=>preference.save(true));}}>
    <fieldset className="space-y-3" disabled={busy||preference.loading}>
      <label className="block text-xs text-zinc-400">Simulation target<select aria-label="Simulation target" className={input} value={mode} onChange={e=>{
        const selected=e.target.value as "source"|"destination";
        preference.edit({mode:selected,target:(selected==="source"?sources:destinations)[0]?.id??""});
      }}><option value="source">Saved source routing</option><option value="destination">Direct Testing receiver</option></select></label>
      <select aria-label="Testing simulation resource" className={input} required value={targets.some(row=>row.id===target)?target:""}
        onChange={e=>preference.edit({target:e.target.value})}><option value="">Select Testing resource</option>
        {targets.map(r=><option key={r.id} value={r.id}>{r.name}</option>)}</select>
      {target&&!targets.some(row=>row.id===target)&&<p className="text-amber-300 text-xs">The saved Testing resource is no longer active. Choose another resource.</p>}
      <label className="block text-xs text-zinc-400">Event type<input className={input} required maxLength={160}
        value={eventType} onChange={e=>preference.edit({event_type:e.target.value})}/></label>
      <label className="block text-xs text-zinc-400">JSON payload<textarea aria-label="JSON payload" className={input+" font-mono"} rows={5}
        required value={data} onChange={e=>preference.edit({payload_json:e.target.value})}/></label>
      <label className="block text-xs text-zinc-400">Simulated receiver response<select aria-label="Simulated receiver response" className={input} value={httpStatus}
        onChange={e=>preference.edit({http_status:Number(e.target.value)})}>{[200,202,400,401,429,500,503].map(code=><option key={code} value={code}>HTTP {code}</option>)}</select></label>
      <p role="status" className="text-xs text-zinc-400">{preference.message}</p>
      {preference.canSave&&<button type="button" className="text-indigo-300 underline text-xs" onClick={()=>void preference.save()}>Save configuration</button>}
      <button className={primary} type="submit" disabled={busy||!targets.some(row=>row.id===target)}>Dispatch signed simulation</button>{" "}
      <button className={button} type="button" disabled={busy} onClick={onReset}>Start new simulation</button>
    </fieldset>
  </form>;
}

function TestingEvents({scope,actor,inv,nav,role}:{scope:Scope;actor:string;inv:Inventory;nav:string;role:string}){
  const [rows,setRows]=useState<Receipt[]>([]),[preview,setPreview]=useState<Preview[]>([]);
  const [policy,setPolicy]=useState<RecoveryPolicy|null>(null);
  const [cursor,setCursor]=useState<string|null>(null),[after,setAfter]=useState("");
  const [version,setVersion]=useState(0),[loading,setLoading]=useState(true),[busy,setBusy]=useState(false);
  const [notice,setNotice]=useState("");
  const pending=useRef(false),alive=useRef(true),requestId=useRef<TestingPending|null>(null);
  const legacyStorage="hookstride.dashboard.testing.pending-event."+scope.workspace+"."+scope.project;
  const requestStorage=testingDraftScope(actor,scope.workspace,scope.project)
    ? "hookstride.dashboard.testing.pending-event.v2."+actor+"."+scope.workspace+"."+scope.project : "";
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
  useEffect(()=>{
    const controller=new AbortController();
    liveRequest(query({workspace:scope.workspace,project:scope.project},"events",after||undefined),{signal:controller.signal})
      .then((response:unknown)=>{
        if(controller.signal.aborted)return;
        if(!record(response)||!Array.isArray(response.results))throw Error("Invalid history");
        const next=response.results.map(r=>readReceipt(r,scope.project));
        if(next.some(r=>!r))throw Error("Invalid Testing history");
        setRows((next as Receipt[]).filter(r=>Date.parse(r.expires_at)>Date.now()));
        setPolicy(recoveryPolicy(response.recovery_policy));
        setCursor(typeof response.next_after==="string"?response.next_after:null);
      }).catch(error=>{if(!controller.signal.aborted&&!unauthorized(error)){setRows([]);setPolicy(null);setCursor(null);setNotice("Testing event history unavailable.");}})
      .finally(()=>{if(!controller.signal.aborted)setLoading(false);});
    return()=>controller.abort();
  },[scope.workspace,scope.project,after,version]);
  useEffect(()=>{
    if(!rows.length)return;const next=Math.min(...rows.map(r=>Date.parse(r.expires_at)));
    const timer=setTimeout(()=>setRows(prev=>prev.filter(r=>Date.parse(r.expires_at)>Date.now())),Math.max(1,next-Date.now()+1));
    return()=>clearTimeout(timer);
  },[rows]);
  async function run(configuration:TestingConfiguration,save:()=>Promise<void>){
    const {mode,target,event_type:eventType,payload_json:data,http_status:httpStatus}=configuration;
    if(!inv.can_manage||pending.current||!(mode==="source"?inv.sources:inv.destinations).some(r=>r.id===target&&r.is_active))return;
    if(!requestStorage){setNotice("Refresh your account before dispatching a simulation.");return;}
    let value:unknown;try{value=JSON.parse(data);if(!record(value))throw Error();}catch{setNotice("Enter a JSON object.");return;}
    pending.current=true;setBusy(true);setNotice("");setPreview([]);
    try{
      const fingerprint=await testingDraftFingerprint(configuration);
      if(!alive.current)return;
      let legacy:null|string=null,stored:null|string=null;
      try{
        legacy=sessionStorage.getItem(legacyStorage);
        stored=sessionStorage.getItem(requestStorage);
      }catch{
        setNotice("Browser storage is unavailable. No simulation was sent. Enable browser storage and retry.");
        return;
      }
      if(legacy!==null){
        setNotice("A previous simulation could not be associated with this account. Check history, then choose Start new simulation if intended.");
        return;
      }
      const existing=requestId.current??parseTestingPending(stored);
      if((stored!==null&&!existing)||(existing&&existing.draft!==fingerprint)){
        setNotice("An earlier simulation is unconfirmed. Check history and retry its original configuration, or choose Start new simulation if intended.");
        return;
      }
      requestId.current=existing??{id:crypto.randomUUID(),draft:fingerprint};
      const opaque=JSON.stringify(requestId.current);
      try{
        sessionStorage.setItem(requestStorage,opaque);
        if(sessionStorage.getItem(requestStorage)!==opaque)throw Error("Unconfirmed pending record");
      }catch{
        setNotice("Browser storage could not record this request. No simulation was sent. Free browser storage and retry.");
        return;
      }
      void save();
      const response=await mutate(scope,{action:"studio-run",studio_actor:actor,fields:{request_id:requestId.current.id,[mode+"_id"]:target,event_type:eventType,payload:value,http_status:httpStatus}});
      const result=eventResult(response,scope.project);
      if(!result)throw Error("Unconfirmed");
      if(!alive.current)return;
      requestId.current=null;if(requestStorage)try{sessionStorage.removeItem(requestStorage);}catch{}
      setPreview(result.preview);setNotice(result.already_recorded?"Existing simulation confirmed. Preview was not retained.":"Simulation recorded. No webhook was sent.");
      setAfter("");setLoading(true);setVersion(v=>v+1);
    }catch(error){if(alive.current&&!unauthorized(error))setNotice("Simulation unconfirmed. Retry the same request, or start a new simulation only if intended.");}
    finally{pending.current=false;if(alive.current)setBusy(false);}
  }
  const outcomes=rows.flatMap(row=>row.deliveries),latest=(d:Outcome)=>d.recovery?.status??d.status,filtered=nav==="dlq"?rows.filter(r=>r.deliveries.some(d=>latest(d)!=="simulated_delivered")):rows;
  return <section className={card}>
    <h2 className="text-sm font-semibold">{nav==="test-studio"?"Test Webhook Studio":nav==="dlq"?"Simulated failure outcomes":"Testing simulation history"}</h2>
    <p className="text-xs text-zinc-400">Actual persisted simulation outcomes, retained for 48 hours. These are never network delivery or Production metrics.</p>
    {nav==="test-studio"&&inv.can_manage&&<TestingStudioForm scope={scope} actor={actor} inv={inv}
      busy={busy} onRun={run} onReset={()=>{try{sessionStorage.removeItem(legacyStorage);if(requestStorage)sessionStorage.removeItem(requestStorage);}catch{
        setNotice("Browser storage is unavailable. The earlier request was not cleared.");return;
      }requestId.current=null;setNotice("New simulation request selected; earlier results remain in history.");}}/>}
    {notice&&<p role="status" className="text-xs">{notice}</p>}
    {preview.map(p=><div className={card} key={p.destination_id}><p className="text-xs font-medium">Computed signed preview · no network sent</p><pre className="text-[11px] whitespace-pre-wrap break-all">{JSON.stringify(p.headers,null,2)}{"\n"}{p.body}</pre><p className="text-xs text-zinc-400">Simulation history does not retain preview payloads or headers. Your private Studio draft is separate.</p></div>)}
    {nav==="overview"&&<div className="grid gap-2 grid-cols-2"><div className={card}>Loaded simulations: {rows.length}</div><div className={card}>Simulated delivered: {outcomes.filter(d=>latest(d)==="simulated_delivered").length}</div><div className={card}>Simulated retrying: {outcomes.filter(d=>latest(d)==="simulated_retrying").length}</div><div className={card}>Simulated failed: {outcomes.filter(d=>latest(d)==="simulated_failed").length}</div><p className="text-xs text-zinc-500">Counts reflect the loaded history page, not live throughput.</p></div>}
    {nav==="dlq"&&policy&&inv.can_manage&&outcomes.some(d=>latest(d)==="simulated_failed"&&inv.destinations.some(r=>r.id===d.destination_id&&r.is_active))&&policy.plan!=="team"&&
      <PlanUpgradeProvider live testing plan={policy.plan} features={null} role={role}>
        <PlanUpgradeNotice feature={policy.plan==="free"?"automatic_replay":"scheduled_replay"} included={false} testingRehearsal
          runtimeNote="Testing records synthetic outcomes only. No background scheduler, payload resend, or network replay runs here." />
      </PlanUpgradeProvider>}
    {nav==="dlq"&&<p className="text-xs text-zinc-400">{policy?"Recovery rehearsals record only synthetic statuses. Automatic policy can be rehearsed explicitly, but no background scheduler, payload resend, or network replay runs here.":"No automatic or manual network replay takes place. Resubmit a synthetic payload in Test Studio to rehearse recovery."}</p>}
    {loading?<p role="status" className="text-xs">Loading Testing history…</p>:filtered.length===0?<p className="text-xs text-zinc-400">No matching Testing simulations in this window.</p>:filtered.map(r=><div className={card} key={r.id}><p className="text-sm">{r.event_type||"Metadata-only simulation"}</p><p className="text-xs font-mono break-all text-zinc-400">{r.id}</p><DashboardDate className="text-xs" value={r.submitted_at}/>{r.deliveries.map(d=><div key={d.id} className="space-y-2"><p className="text-xs">{d.destination_name} · {d.status.replace("simulated_","Simulated ")} · HTTP {d.http_status} · {d.body_size} bytes</p>{d.recovery&&(!inv.can_manage||!inv.destinations.some(receiver=>receiver.id===d.destination_id&&receiver.is_active))&&<p className="text-xs">Latest simulated outcome: {d.recovery.status.replace("simulated_","")} · HTTP {d.recovery.latest_http_status}</p>}{d.recovery&&policy&&inv.can_manage&&["logs","dlq"].includes(nav)&&inv.destinations.some(receiver=>receiver.id===d.destination_id&&receiver.is_active)&&<RecoveryPanel scope={scope} outcome={d} receipt={r} policy={policy} rows={rows} refresh={()=>setVersion(v=>v+1)}/>}</div>)}</div>)}
    {cursor&&<button className={button} type="button" onClick={()=>{setAfter(cursor);setLoading(true);}}>Next page</button>}
    {after&&<button className={button} type="button" onClick={()=>{setAfter("");setLoading(true);}}>Back to recent</button>}
  </section>;
}

export function TestingResourceExperience({actor,workspace,project,nav,role,fallback}:{actor:string;workspace:string;project:string;nav:string;role:string;fallback:ReactNode}){
  const [inv,setInv]=useState<Inventory|null>(null),[loading,setLoading]=useState(true),[version,setVersion]=useState(0);
  const scope={workspace,project};
  const kind=nav==="security"?"keys":nav==="routing"?"routes":nav==="sources"||nav==="destinations"?nav:null;
  const eventView=["overview","logs","dlq","test-studio"].includes(nav);
  const needsInventory=Boolean(kind)||eventView;
  const [error,setError]=useState("");
  const [denied,setDenied]=useState(false);
  useEffect(()=>{
    if(!needsInventory)return;
    const controller=new AbortController();
    liveRequest(query({workspace,project},"resources"),{signal:controller.signal}).then(raw=>{
      if(controller.signal.aborted)return;
      const receipt=readInventory(raw,workspace,project);
      if(!receipt)throw new Error("Invalid Testing resource receipt.");
      setInv(receipt);
      setDenied(false);
      setError("");
    }).catch(error=>{
      if(controller.signal.aborted||unauthorized(error))return;
      const explicitlyDenied=[403,410].includes(error?.status);
      if(explicitlyDenied||error?.status===404)setInv(null);
      setDenied(explicitlyDenied);
      setError("Testing resources could not be refreshed.");
    }).finally(()=>{if(!controller.signal.aborted)setLoading(false);});
    return()=>controller.abort();
  },[workspace,project,version,needsInventory]);
  if(!needsInventory)return fallback;
  if(loading)return <p className={card} role="status">Loading persisted Testing resources…</p>;
  const errorNotice=error&&<div role="status" className={card}>{error}{" "}
    <button className={button} type="button" onClick={()=>setVersion(v=>v+1)}>Retry</button></div>;
  // Older Testing deployments can record scoped simulations before they expose
  // the separate resource inventory. Keep that real API available, never a
  // browser fixture or a fallback after an explicit access denial.
  if(!inv)return denied ? errorNotice : <>{errorNotice}{fallback}</>;
  if(kind)return <>{errorNotice}<ResourcePanel key={kind} scope={scope} kind={kind} inv={inv} refresh={()=>setVersion(v=>v+1)}/></>;
  if(eventView)return <>{errorNotice}<TestingEvents key={actor+":"+workspace+":"+project} scope={scope} actor={actor} inv={inv} nav={nav} role={role}/></>;
  return fallback;
}
