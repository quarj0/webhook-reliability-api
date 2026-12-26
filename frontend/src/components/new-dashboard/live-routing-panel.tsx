"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Pencil, Plus, Trash2, X } from "lucide-react";
import { DeliveryContractDialog } from "./delivery-contract-dialog";
import { CompactSelect } from "./compact-select";
import { ReferenceRouting } from "./reference-routing";
import { PlanUpgradeNotice } from "./plan-upgrade";

const path="/api/dashboard/routing";
const card="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden";
const field="w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-xs text-zinc-100";
const primary="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-2 text-xs text-white hover:bg-indigo-500 disabled:opacity-50";
const secondary="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs text-zinc-200 disabled:opacity-50";

type Source={id:string;name:string;provider:string;routing:string;is_active:boolean;advanced_conditions:boolean;runtime:"django"|"go";has_source_default?:boolean};
type Destination={id:string;name:string;is_active:boolean};
type Route={id:string;source:string;endpoint:string;event_pattern:string;conditions:Record<string,unknown>;is_active:boolean;source_revision:string;legacy_selector:boolean;is_source_default?:boolean};
type Inventory={sources:Source[];routes:Route[];destinations:Destination[];defaultForwarding?:boolean;page:number;hasNext:boolean;hasPrevious:boolean;sourcePage?:number;routePage?:number;sourceHasNext?:boolean;sourceHasPrevious?:boolean;routeHasNext?:boolean;routeHasPrevious?:boolean;capabilities:{create:boolean;edit:boolean;remove:boolean;preview:boolean}};
type Form={id?:string;revision?:string;source:string;endpoint:string;pattern:string;conditionsText:string;active:boolean;sourceDefault?:boolean};
type Publication={source:string;revision:string;state:string;acknowledged:boolean};

async function request<T>(url:string, options:RequestInit={}):Promise<T>{
  const response=await fetch(url,{...options,cache:"no-store",headers:{"Accept":"application/json",
    ...(options.body?{"Content-Type":"application/json"}:{}),...options.headers}});
  const data=await response.json().catch(()=>null);
  if(!response.ok||!data)throw new Error(typeof data?.detail==="string"?data.detail:"Routing backend unavailable.");
  return data as T;
}
const post=<T,>(project:string,data:Record<string,unknown>)=>request<T>(path,{method:"POST",body:JSON.stringify({project_id:project,...data})});
function fetchContract(url:string,options?:RequestInit){return request(url,options);}
async function readInventory(projectId:string,target:number,sourcePage:number,routePage:number,signal?:AbortSignal){
  const deadline=AbortSignal.timeout(20_000);
  const data=await request<Inventory>(path+"?"+new URLSearchParams({project:projectId,page:String(target),sourcePage:String(sourcePage),routePage:String(routePage)}),{signal:signal?AbortSignal.any([signal,deadline]):deadline});
  if(!Array.isArray(data.routes)||!Array.isArray(data.sources)||!Array.isArray(data.destinations)||
      !data.capabilities||typeof data.capabilities.preview!=="boolean")throw new Error("Routing inventory unavailable.");
  return data;
}

export function LiveRoutingPanel({projectId,showPreview=false,resourceRevision="",onChanged}:{projectId:string;showPreview?:boolean;resourceRevision?:string;onChanged?:()=>void}){
  const [inventory,setInventory]=useState<Inventory|null>(null);
  const [page,setPage]=useState(1),[sourcePage,setSourcePage]=useState(1),[routePage,setRoutePage]=useState(1);
  const [busy,setBusy]=useState(false),[stale,setStale]=useState(false);
  const [error,setError]=useState(""),[notice,setNotice]=useState("");
  const [loading,setLoading]=useState(true);
  const [form,setForm]=useState<Form|null>(null),[remove,setRemove]=useState<Route|null>(null);
  const [pending,setPending]=useState<Publication|null>(null);
  const [contract,setContract]=useState<Destination|null>(null);
  const load=useCallback(async(target=1,sourceTarget=1,routeTarget=1,signal?:AbortSignal)=>{
    const data=await readInventory(projectId,target,sourceTarget,routeTarget,signal);
    if(signal?.aborted)return;
    setInventory(data);setPage(target);setSourcePage(sourceTarget);setRoutePage(routeTarget);setStale(false);
  },[projectId]);
  useEffect(()=>{
    const controller=new AbortController();
    queueMicrotask(()=>{
      if(!controller.signal.aborted){setLoading(true);setError("");}
    });
    readInventory(projectId,1,1,1,controller.signal).then(data=>{
      if(!controller.signal.aborted){setInventory(data);setPage(1);setSourcePage(1);setRoutePage(1);setStale(false);}
    }).catch(e=>{if(!controller.signal.aborted){setError(inventoryError(e));setStale(true);}})
      .finally(()=>{if(!controller.signal.aborted)setLoading(false);});
    return ()=>controller.abort();
  },[projectId,resourceRevision]);
  async function changePage(next:number,kind:"destination"|"source"|"route"="destination"){
    if(busy||loading||next<1)return;
    setBusy(true);setError("");
    try{await load(kind==="destination"?next:page,kind==="source"?next:sourcePage,kind==="route"?next:routePage);}catch(e){setError(e instanceof Error?e.message:"Destination inventory unavailable.");}
    finally{setBusy(false);}
  }
  const sources=inventory?.sources.filter(source=>source.routing==="rules")??[];
  const activeSources=sources.filter(source=>source.is_active);
  const endpoints=inventory?.destinations??[];
  const activeEndpoints=endpoints.filter(destination=>destination.is_active);
  const routes=inventory?.routes??[];
  const hasDefault=(id:string)=>sources.some(source=>source.id===id&&source.has_source_default===true)||
    routes.some(route=>route.source===id&&route.is_source_default===true);
  const selectableSources=sources.filter(source=>source.is_active||
    (inventory?.defaultForwarding===true&&!hasDefault(source.id)));
  const sourceName=(id:string)=>sources.find(item=>item.id===id)?.name??id;
  const endpointName=(id:string)=>endpoints.find(item=>item.id===id)?.name??id;
  const selectedSource=sources.find(item=>item.id===form?.source);
  function open(route?:Route){
    setError("");setNotice("");
    setForm(route?{id:route.id,revision:route.source_revision,source:route.source,endpoint:route.endpoint,
      pattern:route.event_pattern,conditionsText:JSON.stringify(route.conditions,null,2),active:route.is_active}:
      {source:selectableSources[0]?.id??"",endpoint:activeEndpoints[0]?.id??"",pattern:"*",conditionsText:"{}",active:true,
        sourceDefault:inventory?.defaultForwarding===true&&!hasDefault(selectableSources[0]?.id??"")});
  }
  async function checkPublication(publication:Publication){
    return post<{revision:string;state:string;acknowledged:boolean;superseded:boolean}>(projectId,
      {action:"publication",source_id:publication.source,revision:publication.revision});
  }
  useEffect(()=>{
    if(!pending)return;
    let cancelled=false,timer:ReturnType<typeof setTimeout>|undefined,attempts=0;
    const check=async()=>{
      try{
        const result=await checkPublication(pending);
        if(cancelled)return;
        if(result.acknowledged){
          setPending(null);setNotice("Saved routing configuration acknowledged by the delivery runtime.");return;
        }
        if(result.superseded){
          setPending(null);setNotice("A newer source revision exists. Refresh and preview the current published routes.");return;
        }
      }catch{/* The accepted configuration remains unconfirmed. */}
      if(!cancelled&&++attempts<8)timer=setTimeout(check,2500);
    };
    timer=setTimeout(check,1800);
    return ()=>{cancelled=true;if(timer)clearTimeout(timer);};
    // The effect tracks exactly the pending source/revision in this project.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  },[pending,projectId]);
  async function mutate(payload:Record<string,unknown>){
    setBusy(true);setError("");setNotice("");
    try{
      const result=await post<{source:string;publication:Omit<Publication,"source">}>(projectId,payload);
      const pub={source:result.source,...result.publication};
      setPending(pub.acknowledged?null:pub);
      setNotice(pub.acknowledged?"Routing configuration saved and acknowledged.":"Saved. Waiting for the delivery runtime to acknowledge this exact revision.");
      setForm(null);setRemove(null);
      try{await load(page,sourcePage,routePage);onChanged?.();}catch{setStale(true);setError("Configuration saved, but inventory refresh failed. Refresh before making another change.");}
    }catch(e){setError(e instanceof Error?e.message:"Routing operation failed.");}
    finally{setBusy(false);}
  }
  async function save(event:FormEvent){
    event.preventDefault();
    if(!form||busy||stale)return;
    if(!form.id&&!inventory?.capabilities.create||form.id&&!inventory?.capabilities.edit)return;
    let conditions:unknown;
    try{conditions=JSON.parse(form.conditionsText);if(!conditions||typeof conditions!=="object"||Array.isArray(conditions))throw new Error();}
    catch{setError("Use a JSON object for conditions. Use {} for event-pattern routing.");return;}
    const shared={event_pattern:form.pattern.trim(),conditions};
    if(form.id)await mutate({action:"edit",route_id:form.id,expected_revision:form.revision,is_active:form.active,...shared});
    else {
      if(form.sourceDefault&&(shared.event_pattern!=="*"||Object.keys(conditions as object).length)){
        setError("Default forwarding must be unfiltered.");return;
      }
      await mutate({action:"create",source_id:form.source,destination_id:form.endpoint,...shared,
        ...(form.sourceDefault?{source_default:true}:{})});
    }
  }
  return <div className="space-y-4">
    <div className={card}>
      <div className="p-4 border-b border-zinc-800/90 flex flex-wrap justify-between items-center gap-3">
        <div><h3 className="text-sm font-semibold text-zinc-100">Active Source-to-Destination Connections</h3><p className="text-xs text-zinc-400 mt-1">Event filters and backend-supported conditions. Transformations are configured per destination.</p></div>
        <div className="flex gap-2"><button className={secondary} disabled={busy||loading} onClick={()=>{onChanged?.();void changePage(page);}}>Refresh</button><button className={primary} disabled={busy||stale||!inventory?.capabilities.create||!selectableSources.length||!activeEndpoints.length} onClick={()=>open()}><Plus className="w-3.5 h-3.5"/>Add Connection</button></div>
      </div>
      {!inventory?<p role="status" className="p-4 text-xs text-zinc-400">{loading||busy?"Loading connection rules…":"Routing inventory unavailable. Select Refresh to try again."}</p>:
      <div className="overflow-x-auto"><table className="w-full text-left text-xs"><thead className="text-zinc-500 uppercase"><tr>{["Source","Destination","Event Filter","Conditions","Status","Actions"].map(label=><th key={label} className="p-3">{label}</th>)}</tr></thead><tbody className="divide-y divide-zinc-800">{routes.map(route=><tr key={route.id}>
        <td className="p-3">{sourceName(route.source)}</td><td className="p-3">{endpointName(route.endpoint)}</td><td className="p-3 font-mono text-indigo-300">{route.event_pattern}</td>
        <td className="p-3 break-all">{route.legacy_selector?"Legacy field selector":route.is_source_default?"Default forwarding":Object.keys(route.conditions).length?JSON.stringify(route.conditions):"—"}</td>
        <td className="p-3">{route.is_active?"Enabled":"Paused"}</td><td className="p-3"><div className="flex gap-2">
        <button aria-label={"Edit connection "+route.event_pattern} title="Edit connection" className={secondary} disabled={busy||stale||!inventory.capabilities.edit||route.legacy_selector} onClick={()=>open(route)}><Pencil className="w-3.5 h-3.5"/></button>
        <button aria-label={"Delete connection "+route.event_pattern} title="Delete connection" className={secondary} disabled={busy||stale||!inventory.capabilities.remove} onClick={()=>{setError("");setRemove(route);}}><Trash2 className="w-3.5 h-3.5"/></button></div></td></tr>)}</tbody></table>{!routes.length&&<p className="p-5 text-center text-xs text-zinc-500">No connections configured.</p>}</div>}
      <div className="p-3 flex flex-wrap items-center gap-2 text-xs text-zinc-400"><button className={secondary} disabled={busy||!inventory?.hasPrevious} onClick={()=>changePage(page-1)}>Prev</button>Destination page {page}<button className={secondary} disabled={busy||!inventory?.hasNext} onClick={()=>changePage(page+1)}>Next</button>
        {inventory?.sourcePage!==undefined&&<><button className={secondary} disabled={busy||!inventory.sourceHasPrevious} onClick={()=>changePage(sourcePage-1,"source")}>Prev sources</button>Source page {sourcePage}<button className={secondary} disabled={busy||!inventory.sourceHasNext} onClick={()=>changePage(sourcePage+1,"source")}>Next sources</button></>}
        {inventory?.routePage!==undefined&&<><button className={secondary} disabled={busy||!inventory.routeHasPrevious} onClick={()=>changePage(routePage-1,"route")}>Prev connections</button>Connection page {routePage}<button className={secondary} disabled={busy||!inventory.routeHasNext} onClick={()=>changePage(routePage+1,"route")}>Next connections</button></>}
        <span>Names outside the current source or destination page are shown as IDs.</span></div>
      {notice&&<p role="status" className="p-3 text-xs text-zinc-300">{notice}</p>}
      {pending&&<p className="p-3 text-xs text-amber-300">The saved rule is pending runtime publication. Previously accepted events are not changed. <button className={secondary} disabled={busy} onClick={()=>setPending({...pending})}>Check publication</button></p>}
      {error&&!form&&!remove&&<p role="alert" className="p-3 text-xs text-rose-300">{error}</p>}
    </div>
    {showPreview&&<LiveRoutingPreview projectId={projectId} sources={activeSources}
      unavailableReason={!inventory?(loading||busy?"Loading routing sources…":"Refresh the connection list to load routing sources."):
        stale?"Refresh the connection list before previewing.":!activeSources.length?"Create or resume an event-filter source to preview routes.":
        !inventory.capabilities.preview?"Routing preview is unavailable for this project or role.":""}
    />}
    {showPreview&&inventory&&<ReferenceRouting projectId={projectId} request={fetchContract}/>}
    {showPreview&&inventory&&<div className={card+" p-4 space-y-3"}><h3 className="text-sm font-semibold">Delivery Transformations</h3><p className="text-xs text-zinc-400">Configure the signed envelope, raw JSON or mapped fields for a destination. Preview uses the backend delivery renderer and never dispatches an event.</p>
      <div className="flex flex-wrap gap-2">{endpoints.map(item=><button key={item.id} className={secondary} disabled={busy} onClick={()=>setContract(item)}>Configure {item.name}</button>)}</div>{!endpoints.length&&<p className="text-xs text-zinc-500">No destinations on this page.</p>}</div>}
    {contract&&<DeliveryContractDialog projectId={projectId} item={contract} request={fetchContract} close={()=>setContract(null)}/>}
    {form&&<div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><form role="dialog" aria-modal="true" aria-label={form.id?"Edit Connection":"Create Connection"} className="w-full max-w-lg max-h-[90vh] overflow-y-auto rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4" onSubmit={save}>
      <div className="flex justify-between"><h3 className="text-sm font-semibold">{form.id?"Edit Connection":"Create Connection"}</h3><button type="button" aria-label="Close connection dialog" disabled={busy} onClick={()=>setForm(null)}><X className="w-4 h-4"/></button></div>
      {form.id?<p className="text-xs text-zinc-300">{sourceName(form.source)} → {endpointName(form.endpoint)}. To change the association, create a separate connection.</p>:<>
        <fieldset disabled={busy} className="space-y-3"><div className="text-xs space-y-1"><span>Source</span><CompactSelect label="Source" value={form.source} onChange={source=>{
          const sourceDefault=inventory?.defaultForwarding===true&&!hasDefault(source);
          setForm({...form,source,conditionsText:"{}",sourceDefault,...(sourceDefault?{pattern:"*"}:{})});
        }} groups={[{options:selectableSources.map(item=>({value:item.id,label:item.name+(item.is_active?"":" (paused)")}))}]}/></div>
        <div className="text-xs space-y-1"><span>Destination</span><CompactSelect label="Destination" value={form.endpoint} onChange={endpoint=>setForm({...form,endpoint})} groups={[{options:activeEndpoints.map(item=>({value:item.id,label:item.name}))}]}/></div></fieldset>
      </>}
      {!form.id&&inventory?.defaultForwarding&&!hasDefault(form.source)&&
        <label className="flex gap-2 items-start text-xs"><input type="checkbox" checked={form.sourceDefault===true}
          disabled={busy||!selectedSource?.is_active} onChange={e=>setForm({...form,sourceDefault:e.target.checked,
            ...(e.target.checked?{pattern:"*",conditionsText:"{}"}:{})})}/>
          <span>Default forwarding (no custom rule slot). {!selectedSource?.is_active?"Activate this source in Inbound Sources after saving.":""}</span></label>}
      <label className="block text-xs space-y-1">Event Filter<input className={field} required maxLength={160} disabled={busy||(!form.id&&form.sourceDefault===true)} value={form.pattern} onChange={e=>setForm({...form,pattern:e.target.value})}/><span className="text-zinc-500">{selectedSource?.provider==="shopify"?"Use * or shopify.event.":"Use one exact event type or a trailing wildcard."}</span></label>
      <details className="rounded-lg border border-zinc-800 p-3 space-y-3" open={form.conditionsText.trim()!=="{}"}><summary className="text-xs font-medium cursor-pointer">Advanced conditions</summary>
        <label className="block text-xs space-y-1">Payload conditions (JSON)<textarea aria-label="Payload conditions (JSON)" className={field+" font-mono"} rows={5} maxLength={4096} required disabled={busy||(!form.id&&(form.sourceDefault||!selectedSource?.advanced_conditions))} value={form.conditionsText} onChange={e=>setForm({...form,conditionsText:e.target.value})}/></label>
        <PlanUpgradeNotice feature="advanced_routing" included={selectedSource?.advanced_conditions===true?true:undefined} runtimeNote="The source must also support advanced conditions." onBeforeBilling={()=>setForm(null)}/>
        <p className="text-xs text-zinc-400">{selectedSource?.advanced_conditions?"Use all/any with 1–5 eq or exists predicates, for example:":"Advanced routing is restricted by the backend plan and source capabilities. Use {} for event-pattern routing."}</p><code className="text-[11px] break-all text-zinc-400">{'{"mode":"all","rules":[{"path":"data.paid","op":"eq","value":true}]}'}</code>
      </details>
      {form.id&&<label className="flex gap-2 items-center text-xs"><input type="checkbox" checked={form.active} disabled={busy} onChange={e=>setForm({...form,active:e.target.checked})}/>Enable connection</label>}
      {error&&<p role="alert" className="text-xs text-rose-300">{error}</p>}
      <div className="flex justify-end gap-2"><button type="button" className={secondary} disabled={busy} onClick={()=>setForm(null)}>Cancel</button><button type="submit" className={primary} disabled={busy}>{busy?"Saving…":"Save Connection"}</button></div>
    </form></div>}
    {remove&&<div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><div role="dialog" aria-modal="true" aria-label="Delete Connection" className="w-full max-w-md p-5 space-y-4 rounded-xl bg-[#111113] border border-zinc-800"><h3 className="text-sm font-semibold">Delete connection?</h3><p className="text-xs text-zinc-400">{sourceName(remove.source)} → {endpointName(remove.endpoint)}. This changes future routing after publication; existing deliveries and history remain.</p>{error&&<p role="alert" className="text-xs text-rose-300">{error}</p>}<div className="flex justify-end gap-2"><button className={secondary} disabled={busy} onClick={()=>setRemove(null)}>Cancel</button><button className="rounded bg-rose-600 text-white px-3 py-2 text-xs disabled:opacity-50" disabled={busy||stale} onClick={()=>mutate({action:"delete",route_id:remove.id,expected_revision:remove.source_revision})}>{busy?"Deleting…":"Confirm Deletion"}</button></div></div></div>}
  </div>;
}

function inventoryError(error:unknown){
  if(error instanceof Error&&error.name==="TimeoutError")return "Routing inventory took too long to load.";
  return error instanceof Error?error.message:"Routing inventory unavailable.";
}

function LiveRoutingPreview({projectId,sources,unavailableReason}:{projectId:string;sources:Source[];unavailableReason:string}){
  const enabled=!unavailableReason;
  const [sourceId,setSourceId]=useState(""),[eventType,setEventType]=useState(""),[payload,setPayload]=useState("{}");
  const [result,setResult]=useState<{basis:string;destinations:{id:string;name:string}[]}|null>(null);
  const [busy,setBusy]=useState(false),[error,setError]=useState("");
  async function preview(event:FormEvent){
    event.preventDefault();if(busy||!enabled||!sources.some(source=>source.id===sourceId))return;
    setBusy(true);setError("");setResult(null);
    try{
      const value=JSON.parse(payload);
      if(!value||typeof value!=="object"||Array.isArray(value))throw new Error("Enter a JSON object.");
      setResult(await post(projectId,{action:"preview",source_id:sourceId,event_type:eventType.trim(),payload_json:payload}));
    }catch(e){setError(e instanceof Error?e.message:"Preview unavailable.");}
    finally{setBusy(false);}
  }
  return <form className={card+" p-4 space-y-4"} onSubmit={preview}>
    <div><h3 className="text-sm font-semibold text-zinc-100">Routing Rule Preview</h3><p className="text-xs text-zinc-400 mt-1">Evaluate published routes with a normalized sample event. No signature verification, quota charge or delivery is attempted.</p></div>
    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4"><label className="block text-xs space-y-1">Routing source<select aria-label="Routing source" className={field} required disabled={busy||!enabled} value={sourceId} onChange={e=>{setSourceId(e.target.value);setResult(null);}}><option value="">Select source</option>{sources.map(source=><option key={source.id} value={source.id}>{source.name}</option>)}</select></label>
      <label className="block text-xs space-y-1">Routing event type<input aria-label="Routing event type" className={field} required maxLength={160} disabled={busy||!enabled} placeholder="order.created" value={eventType} onChange={e=>{setEventType(e.target.value);setResult(null);}}/></label></div>
    <label className="block text-xs space-y-1">Routing payload (JSON)<textarea aria-label="Routing payload (JSON)" className={field+" font-mono"} rows={4} maxLength={16384} disabled={busy||!enabled} value={payload} onChange={e=>{setPayload(e.target.value);setResult(null);}}/></label>
    <button type="submit" className={primary} disabled={busy||!enabled||!sourceId||!eventType.trim()}>{busy?"Evaluating…":"Preview Routes"}</button>
    {unavailableReason&&<p role="status" className="text-xs text-zinc-500">{unavailableReason}</p>}
    {error&&<p role="alert" className="text-xs text-rose-300">{error}</p>}
    {result&&<div role="status" className="space-y-2 text-xs"><p className="text-zinc-400">Backend preview · {result.basis} configuration</p>{result.destinations.length?result.destinations.map(item=><p key={item.id} className="rounded-lg border border-zinc-800 p-3 text-zinc-200">{item.name} · Matched</p>):<p className="text-zinc-400">No matching routes.</p>}</div>}
  </form>;
}
