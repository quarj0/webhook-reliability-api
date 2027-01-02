import { NextRequest, NextResponse } from "next/server";
import { djangoFetch } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const headers = {"Cache-Control": "private, no-store"};
const reply = (data:unknown,status=200) => NextResponse.json(data,{status,headers});
const fail = (status:number) => reply({detail: ({
  400:"Invalid route or sample. Check the event filter, conditions and selection.",
  401:"Session expired. Sign in again.",403:"Your role or plan does not permit this operation.",
  404:"Resource unavailable.",405:"This routing operation is not available.",
  409:"Routing configuration changed or is unavailable. Refresh before retrying.",
  413:"Sample is too large.",429:"Too many requests. Try again.",
} as Record<number,string>)[status] ?? "Routing backend unavailable."},
[400,401,403,404,405,409,413,429].includes(status)?status:503);
type Row=Record<string,unknown>;
const record=(value:unknown):value is Row=>!!value&&typeof value==="object"&&!Array.isArray(value);
const uuid=(value:unknown):value is string=>typeof value==="string"&&/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(value);
const revision=(value:unknown):value is string=>typeof value==="string"&&value.length<=64&&Number.isFinite(Date.parse(value));
const exact=(body:Row,keys:string[])=>Object.keys(body).length===keys.length&&keys.every(key=>Object.hasOwn(body,key));
function canonical(value:unknown):string{
  if(Array.isArray(value))return "["+value.map(canonical).join(",")+"]";
  if(record(value))return "{"+Object.keys(value).sort().map(key=>JSON.stringify(key)+":"+canonical(value[key])).join(",")+"}";
  return JSON.stringify(value);
}
const pattern=(value:unknown):value is string=>typeof value==="string"&&value.length<=160&&/^(?:[A-Za-z0-9._:-]+\*?|\*)$/.test(value);
function conditions(value:unknown):boolean{
  if(!record(value))return false;
  if(Object.keys(value).length===0)return true;
  if(!exact(value,["mode","rules"])||!["all","any"].includes(String(value.mode))||
     !Array.isArray(value.rules)||value.rules.length<1||value.rules.length>5||JSON.stringify(value).length>4096)return false;
  return value.rules.every(rule=>{
    if(!record(rule)||typeof rule.path!=="string"||rule.path.length>160||
       !/^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*){0,7}$/.test(rule.path)||
       rule.path.split(".").some(part=>["__proto__","constructor","prototype"].includes(part)))return false;
    const v=rule.value;
    return rule.op==="exists"?exact(rule,["path","op"]):
      rule.op==="eq"&&exact(rule,["path","op","value"])&&(v===null||typeof v==="boolean"||
        (typeof v==="string"&&v.length<=255)||(typeof v==="number"&&Number.isFinite(v)&&Math.abs(v)<=Number.MAX_SAFE_INTEGER));
  });
}
async function read(token:string,path:string){
  try{
    const response=await djangoFetch(path,{signal:AbortSignal.timeout(7000)},token);
    return {status:response.status,data:await response.json().catch(()=>null) as unknown,environmentReceipt:response.headers.get("X-Hookstride-Project-Environment")};
  }catch{return {status:503,data:null};}
}
async function allowedMethods(token:string,path:string){
  try{
    const response=await djangoFetch(path,{method:"OPTIONS",signal:AbortSignal.timeout(5000)},token);
    return new Set(response.ok?(response.headers.get("allow")??"").split(",").map(method=>method.trim()):[]);
  }catch{return new Set<string>();}
}
async function allowed(token:string,path:string,method:string){
  return (await allowedMethods(token,path)).has(method);
}
async function access(projectId:string){
  const token=await sessionToken();
  if(!token)return {error:fail(401)};
  // Verify the exact version and environment on the same authenticated,
  // uncached inventory; no project-resource request may precede that receipt.
  const inventory=await read(token,"/control/v2/projects/?environment=production");
  if(inventory.status!==200)return {error:fail(inventory.status)};
  if(inventory.environmentReceipt!=="v1:production")return {error:fail(409)};
  if(!Array.isArray(inventory.data)||!inventory.data.every(p=>record(p)&&uuid(p.id)&&uuid(p.account_id)&&p.environment==="production"&&p.is_active===true))return {error:fail(502)};
  const project=inventory.data.find(p=>p.id===projectId);
  if(!project)return {error:fail(404)};
  return {token,root:"/control/v2/projects/"+projectId+"/",canManage:["developer","admin","owner"].includes(String(project.role))};
}
function sourceRow(value:unknown){
  if(!record(value)||!uuid(value.id)||typeof value.name!=="string"||typeof value.provider!=="string"||
     typeof value.routing!=="string"||typeof value.is_active!=="boolean")return null;
  return {id:value.id,name:value.name,provider:value.provider,routing:value.routing,is_active:value.is_active,
    advanced_conditions:value.advanced_conditions===true,runtime:value.runtime==="go"?"go":"django",
    has_source_default:value.has_source_default===true};
}
function routeRow(value:unknown){
  if(!record(value)||!uuid(value.id)||!uuid(value.source)||!uuid(value.endpoint)||!pattern(value.event_pattern)||
     !conditions(value.conditions)||typeof value.is_active!=="boolean"||!revision(value.source_revision)||
     typeof value.match_path!=="string"||typeof value.match_value!=="string"||
     (value.is_source_default!==undefined&&typeof value.is_source_default!=="boolean")||
     (value.is_source_default===true&&(value.event_pattern!=="*"||Object.keys(value.conditions as Row).length||value.match_path||value.match_value)))return null;
  return {id:value.id,source:value.source,endpoint:value.endpoint,event_pattern:value.event_pattern,conditions:value.conditions,
    is_active:value.is_active,source_revision:value.source_revision,legacy_selector:!!(value.match_path||value.match_value),
    is_source_default:value.is_source_default===true};
}
function destinationRow(value:unknown){
  if(!record(value)||!uuid(value.id)||typeof value.name!=="string"||typeof value.is_active!=="boolean")return null;
  return {id:value.id,name:value.name,is_active:value.is_active};
}
function rows<T>(value:unknown,convert:(v:unknown)=>T|null):T[]|null{
  if(!Array.isArray(value))return null;
  const result=value.map(convert);
  if(result.some(v=>v===null))return null;
  return result as T[];
}
const pageSize=100;
// Production reports a connection policy even when default forwarding is disabled.
// Only older inventories without a policy may omit the project receipt.
function scopedInventory(value:unknown,project:string,required:boolean){
  return record(value)&&(value.project_id===project||(!required&&value.project_id===undefined));
}
function hasConnectionPolicy(value:unknown){
  return record(value)&&Object.hasOwn(value,"connection_count_policy");
}
function defaultForwardingSupported(value:unknown){
  const policy=record(value)&&record(value.connection_count_policy)?value.connection_count_policy:null;
  return policy?.unlimited===true&&policy.commercial_limit===null&&policy.default_forwarding===true;
}
function pageInfo(raw:unknown,length:number,page:number,legacy=false){
  if(!record(raw)||length>pageSize)return null;
  const offset=(page-1)*pageSize;
  if(legacy&&raw.count===undefined&&page===1)return {hasNext:false,hasPrevious:false};
  if(typeof raw.count!=="number"||!Number.isSafeInteger(raw.count)||raw.count<0||
    raw.limit!==pageSize||raw.offset!==offset||length>Math.max(0,raw.count-offset))return null;
  return {hasNext:raw.count>offset+length,hasPrevious:page>1};
}
async function inventory(token:string,root:string,sourcePage:number,routePage:number){
  const sourceQuery=new URLSearchParams({routing:"rules",limit:String(pageSize),offset:String((sourcePage-1)*pageSize),sort:"name"});
  const routeQuery=new URLSearchParams({limit:String(pageSize),offset:String((routePage-1)*pageSize)});
  const [sources,route]=await Promise.all([read(token,root+"incoming/sources/?"+sourceQuery),read(token,root+"incoming/route-lifecycle/?"+routeQuery)]);
  if(sources.status!==200)return {error:fail(sources.status)};
  if(route.status!==200)return {error:fail(route.status)};
  const ss=record(sources.data)?rows(sources.data.sources,sourceRow):null;
  const rr=record(route.data)?rows(route.data.routes,routeRow):null;
  const defaultForwarding=defaultForwardingSupported(sources.data);
  const project=root.split("/")[4];
  const scoped=hasConnectionPolicy(sources.data);
  if(!scopedInventory(sources.data,project,scoped)||!scopedInventory(route.data,project,scoped))return {error:fail(502)};
  if(defaultForwarding&&(!record(sources.data)||!Array.isArray(sources.data.sources)||
    !sources.data.sources.every(row=>record(row)&&typeof row.has_source_default==="boolean")))return {error:fail(502)};
  if(!ss||!rr||new Set(ss.map(x=>x.id)).size!==ss.length||new Set(rr.map(x=>x.id)).size!==rr.length||
     rr.some(x=>ss.some(source=>source.id===x.source&&source.routing!=="rules")))return {error:fail(502)};
  const sp=pageInfo(sources.data,ss.length,sourcePage);
  const rp=pageInfo(route.data,rr.length,routePage,!scoped);
  if(!sp||!rp)return {error:fail(502)};
  const defaults=rr.filter(route=>route.is_source_default);
  // Existing default routes remain readable when the project cannot create new ones.
  // Only accept them from a scoped, paginated inventory with an explicit policy.
  if(defaults.length && !defaultForwarding && (
    !record(sources.data) || sources.data.project_id!==project ||
    !record(sources.data.connection_count_policy) ||
    sources.data.connection_count_policy.default_forwarding!==false ||
    !record(route.data) || route.data.project_id!==project || route.data.count===undefined
  ))return {error:fail(502)};
  if(new Set(defaults.map(route=>route.source)).size!==defaults.length)return {error:fail(502)};
  return {sources:ss,routes:rr,defaultForwarding,sourcePage,routePage,
    sourceHasNext:sp.hasNext,sourceHasPrevious:sp.hasPrevious,routeHasNext:rp.hasNext,routeHasPrevious:rp.hasPrevious};
}
async function exactSource(token:string,root:string,id:string){
  const query=new URLSearchParams({source_id:id,q:id,limit:"1"});
  const result=await read(token,root+"incoming/sources/?"+query);
  if(result.status!==200)return {error:fail(result.status)};
  const list=record(result.data)?rows(result.data.sources,sourceRow):null;
  const defaultForwarding=defaultForwardingSupported(result.data);
  const scoped=hasConnectionPolicy(result.data);
  if(!scopedInventory(result.data,root.split("/")[4],scoped))return {error:fail(502)};
  if(defaultForwarding&&(!record(result.data)||
    !Array.isArray(result.data.sources)||!result.data.sources.every(row=>record(row)&&typeof row.has_source_default==="boolean")))return {error:fail(502)};
  if(!list||list.length>1)return {error:fail(502)};
  const source=list.find(item=>item.id===id);
  if(!source)return {error:fail(404)};
  return {source,defaultForwarding,scoped};
}
async function exactRoute(token:string,root:string,id:string){
  const result=await read(token,root+"incoming/route-lifecycle/?"+new URLSearchParams({route_id:id,limit:"1"}));
  if(result.status!==200)return {error:fail(result.status)};
  const list=record(result.data)?rows(result.data.routes,routeRow):null;
  if(!scopedInventory(result.data,root.split("/")[4],false))return {error:fail(502)};
  if(!list||list.length>pageSize)return {error:fail(502)};
  const matches=list.filter(item=>item.id===id);
  return matches.length===1?{route:matches[0],scoped:record(result.data)&&result.data.project_id!==undefined}:{error:fail(matches.length?502:404)};
}
function publication(value:unknown, sourceId:string){
  if(!record(value)||value.id!==sourceId||!revision(value.revision)||typeof value.is_active!=="boolean"||
     !["active","paused","pending","unavailable"].includes(String(value.state)))return null;
  const acknowledged=value.state===(value.is_active?"active":"paused");
  if("acknowledged" in value&&value.acknowledged!==acknowledged)return null;
  return {revision:value.revision,state:value.state,acknowledged};
}

export async function GET(request:NextRequest){
  const q=request.nextUrl.searchParams;
  const project=q.get("project"),page=q.get("page")??"1";
  const sourcePage=q.get("sourcePage")??"1",routePage=q.get("routePage")??"1";
  if(!uuid(project)||![page,sourcePage,routePage].every(value=>/^[1-9]\d{0,3}$/.test(value))||
     Number(sourcePage)>1001||Number(routePage)>1001||
     [...q.keys()].some(key=>!["project","page","sourcePage","routePage"].includes(key)||q.getAll(key).length!==1))return fail(400);
  const auth=await access(project);
  if(auth.error)return auth.error;
  const {token,root,canManage}=auth;
  const [data,dest]=await Promise.all([inventory(token!,root!,Number(sourcePage),Number(routePage)),read(token!,root!+"destinations/?page="+page)]);
  if(data.error)return data.error;
  if(dest.status!==200)return fail(dest.status);
  const dd=record(dest.data)?rows(dest.data.results,destinationRow):null;
  if(!dd||!record(dest.data)||!(dest.data.next===null||typeof dest.data.next==="string")||
     !(dest.data.previous===null||typeof dest.data.previous==="string"))return fail(502);
  const firstRoute=data.routes![0],firstSource=data.sources!.find(s=>s.routing==="rules"&&s.is_active);
  const [create,changes,preview,sourceLifecycle]=await Promise.all([
    canManage&&allowed(token!,root!+"incoming/route-lifecycle/","POST"),
    canManage&&!!firstRoute?allowedMethods(token!,root!+"incoming/route-lifecycle/"+firstRoute.id+"/"):new Set<string>(),
    canManage&&!!firstSource&&allowed(token!,root!+"incoming/sources/"+firstSource.id+"/routing-preview/","POST"),
    canManage&&!!data.sources![0]&&allowed(token!,root!+"incoming/sources/"+data.sources![0].id+"/lifecycle/","PATCH"),
  ]);
  return reply({...data,destinations:dd,page:Number(page),hasNext:dest.data.next!==null,hasPrevious:dest.data.previous!==null,
    capabilities:{create:!!create,edit:changes.has("PATCH"),remove:changes.has("DELETE"),preview:!!preview,sourceLifecycle:!!sourceLifecycle}});
}

export async function POST(request:NextRequest){
  if(!validRequestOrigin(request))return fail(403);
  let body:unknown;
  try{
    if(Number(request.headers.get("content-length")??0)>32*1024)return fail(413);
    const raw=await request.text();
    if(new TextEncoder().encode(raw).length>32*1024)return fail(413);
    body=JSON.parse(raw);
  }catch{return fail(400);}
  if(!record(body)||!uuid(body.project_id)||!["create","edit","delete","preview","publication","source_state","source_toggle","source_delete"].includes(String(body.action)))return fail(400);
  const action=String(body.action),common=["action","project_id"];
  const keys=action==="create"?[...common,"source_id","destination_id","event_pattern","conditions",...(Object.hasOwn(body,"source_default")?["source_default"]:[])]:
    action==="edit"?[...common,"route_id","expected_revision","event_pattern","conditions","is_active"]:
    action==="delete"?[...common,"route_id","expected_revision"]:
    action==="preview"?[...common,"source_id","event_type","payload_json"]:
    action==="publication"?[...common,"source_id","revision"]:
    action==="source_toggle"?[...common,"source_id","is_active"]:[...common,"source_id"];
  if(!exact(body,keys))return fail(400);
  if((action==="create"||action==="edit")&&(!pattern(body.event_pattern)||!conditions(body.conditions)))return fail(400);
  if(action==="create"&&(!uuid(body.source_id)||!uuid(body.destination_id)||
    (Object.hasOwn(body,"source_default")&&typeof body.source_default!=="boolean")))return fail(400);
  if((action==="edit"||action==="delete")&&(!uuid(body.route_id)||!revision(body.expected_revision)))return fail(400);
  if(action==="edit"&&typeof body.is_active!=="boolean")return fail(400);
  if((action==="preview"||action==="publication"||action.startsWith("source_"))&&!uuid(body.source_id))return fail(400);
  if(action==="source_toggle"&&typeof body.is_active!=="boolean")return fail(400);
  let sample:string|undefined;
  if(action==="preview"){
    if(typeof body.event_type!=="string"||!body.event_type.trim()||body.event_type.length>160||
       typeof body.payload_json!=="string"||new TextEncoder().encode(body.payload_json).length>16*1024)return fail(400);
    try{if(!record(JSON.parse(body.payload_json)))return fail(400);}catch{return fail(400);}
    sample='{"event_type":'+JSON.stringify(body.event_type)+',"payload":'+body.payload_json+'}';
  }
  if(action==="publication"&&!revision(body.revision))return fail(400);
  const auth=await access(body.project_id);
  if(auth.error)return auth.error;
  if(!auth.canManage)return fail(403);
  const {token,root}=auth;
  const routeResult=(action==="edit"||action==="delete")
    ? await exactRoute(token!,root!,String(body.route_id)):null;
  if(routeResult?.error)return routeResult.error;
  const route=routeResult?.route;
  const sourceResult=await exactSource(token!,root!,route?.source??String(body.source_id));
  if(sourceResult.error||!sourceResult.source)return sourceResult.error??fail(404);
  if(routeResult&&sourceResult.scoped&&!routeResult.scoped)return fail(502);
  const source=sourceResult.source;
  if(action.startsWith("source_")){
    const lifecycle=root!+"incoming/sources/"+source.id+"/lifecycle/";
    const status=await read(token!,lifecycle);
    if(status.status!==200)return fail(status.status);
    const observed=publication(status.data,source.id);
    if(!observed||!record(status.data)||typeof status.data.is_active!=="boolean")return fail(502);
    if(action==="source_state")return reply({...observed,is_active:status.data.is_active});
    const method=action==="source_toggle"?"PATCH":"DELETE";
    if(action==="source_delete"&&(status.data.is_active!==false||!observed.acknowledged||observed.state!=="paused"))return fail(409);
    if(!await allowed(token!,lifecycle,method))return fail(405);
    try{
      const response=await djangoFetch(lifecycle,{method,body:method==="PATCH"?JSON.stringify({is_active:body.is_active}):undefined,signal:AbortSignal.timeout(15000)},token!);
      if(!response.ok)return fail(response.status);
      if(method==="DELETE"){
        if(response.status!==204)return fail(502);
        return reply({id:source.id,deleted:true});
      }
      if(![200,202].includes(response.status))return fail(502);
      const result:unknown=await response.json();
      const published=publication(result,source.id);
      if(!published||!record(result)||result.is_active!==body.is_active||published.acknowledged!==(response.status===200))return fail(502);
      return reply({...published,is_active:result.is_active},response.status);
    }catch{return fail(503);}
  }
  if((action==="edit"||action==="delete")&&!route)return fail(404);
  if(route&&route.source_revision!==body.expected_revision)return fail(409);
  if(source.routing!=="rules")return fail(404);
  if(action==="publication"){
    const result=await read(token!,root!+"incoming/sources/"+source.id+"/lifecycle/");
    if(result.status!==200)return fail(result.status);
    const published=publication(result.data,source.id);
    if(!published)return fail(502);
    return reply({...published,acknowledged:published.revision===body.revision&&published.acknowledged,
      superseded:published.revision!==body.revision});
  }
  let path=root!+"incoming/route-lifecycle/",method="POST",payload:unknown;
  if(action==="preview"){
    if(!source.is_active)return fail(409);
    path=root!+"incoming/sources/"+source.id+"/routing-preview/";
  }else if(action==="create"){
    const sourceDefault=body.source_default===true;
    if(sourceDefault&&(!sourceResult.defaultForwarding||body.event_pattern!=="*"||
      Object.keys(body.conditions as Row).length||source.has_source_default))return fail(400);
    if((!source.is_active&&!sourceDefault)||(Object.keys(body.conditions as Row).length&&!source.advanced_conditions))return fail(403);
    const d=await read(token!,root!+"destinations/"+body.destination_id+"/");
    if(d.status!==200)return fail(d.status);
    const endpoint=destinationRow(d.data);
    if(!endpoint||endpoint.id!==body.destination_id||!endpoint.is_active)return fail(409);
    payload={source:source.id,endpoint:body.destination_id,event_pattern:body.event_pattern,conditions:body.conditions,
      ...(sourceDefault?{source_default:true}:{})};
  }else{
    path+=route!.id+"/";
    method=action==="edit"?"PATCH":"DELETE";
    if(action==="edit"&&route!.legacy_selector)return fail(409);
    payload=action==="edit"?{expected_revision:body.expected_revision,event_pattern:body.event_pattern,conditions:body.conditions,is_active:body.is_active}:
      {expected_revision:body.expected_revision};
  }
  if(!await allowed(token!,path,method))return fail(405);
  try{
    const response=await djangoFetch(path,{method,body:sample??JSON.stringify(payload),signal:AbortSignal.timeout(15000)},token!);
    if(!response.ok)return fail(response.status);
    if(action==="create"?response.status!==201:action==="preview"?response.status!==200:![200,202].includes(response.status))return fail(502);
    const result:unknown=await response.json();
    if(action==="preview"){
      if(response.status!==200||!record(result)||result.source!==source.id||result.preview_only!==true||
         !["published","saved"].includes(String(result.basis))||!Array.isArray(result.destinations)||
         !result.destinations.every(v=>record(v)&&uuid(v.id)&&typeof v.name==="string"))return fail(502);
      return reply({preview_only:true,basis:result.basis,destinations:result.destinations.map(v=>({id:v.id,name:v.name}))});
    }
    if(!record(result)||!uuid(result.id)||result.source!==source.id||
       (route&&result.id!==route.id)||result.deleted!==(action==="delete"))return fail(502);
    const published=publication(result.publication,source.id);
    if(!published)return fail(502);
    const updated=result.route===null?null:routeRow(result.route);
    if(action==="delete"?result.route!==null:
       !updated||updated.id!==result.id||updated.source!==source.id||updated.source_revision!==published.revision||
       updated.endpoint!==(route?.endpoint??body.destination_id)||updated.event_pattern!==body.event_pattern||
       canonical(updated.conditions)!==canonical(body.conditions)||updated.is_active!==(action==="edit"?body.is_active:true))return fail(502);
    return reply({id:result.id,source:source.id,route:updated,publication:published},response.status);
  }catch{return fail(503);}
}
