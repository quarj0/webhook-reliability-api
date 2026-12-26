/** Scope-aware metadata validation for the separate Testing resource API. */
export const testingId=(v:unknown):v is string=>typeof v==="string"&&/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(v);
export const record=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==="object"&&!Array.isArray(v);
const date=(v:unknown):v is string=>typeof v==="string"&&Number.isFinite(Date.parse(v));
const str=(v:unknown,n:number):v is string=>typeof v==="string"&&v.length<=n;
export type Kind="sources"|"destinations"|"routes"|"keys";
export const kinds:Kind[]=["sources","destinations","routes","keys"];
export type Resource={id:string;project_id:string;environment:"testing";name?:string;updated_at?:string;is_active?:boolean;
  provider?:string;url?:string;signing_protocol?:"legacy"|"standard";source_id?:string;destination_id?:string;event_pattern?:string;
  conditions?:Record<string,unknown>;payload_format?:string;field_map?:Record<string,unknown>;is_source_default?:boolean;masked_key?:string;
  scopes?:string[];expires_at?:string;revoked_at?:string|null};
export type Inventory={project_id:string;account_id:string;environment:"testing";providers:string[];key_scopes:string[];
  can_manage:boolean;can_manage_keys:boolean;connection_count_policy?:{unlimited:true;commercial_limit:null;default_forwarding:true;simulation_only:true};sources:Resource[];destinations:Resource[];routes:Resource[];keys:Resource[]};
const scopeOptions=["events:read","events:write"];
export function resource(v:unknown,project:string,kind:Kind):Resource|null{
  if(!record(v)||!testingId(v.id)||v.project_id!==project||v.environment!=="testing")return null;
  const base:Resource={id:v.id,project_id:project,environment:"testing"};
  if(kind!=="routes"){
    if(!str(v.name,100)||!v.name.trim())return null;base.name=v.name;
  }
  if(kind==="keys"){
    if(!str(v.masked_key,40)||!/^whtest_[a-f0-9]{8}…[a-f0-9]{4}$/.test(v.masked_key)||!Array.isArray(v.scopes)||
       !v.scopes.length||v.scopes.length>2||v.scopes.some(x=>!scopeOptions.includes(x))||
       new Set(v.scopes).size!==v.scopes.length||!date(v.expires_at)||v.revoked_at!==null&&!date(v.revoked_at))return null;
    return {...base,masked_key:v.masked_key,scopes:v.scopes,expires_at:v.expires_at,revoked_at:v.revoked_at};
  }
  if(typeof v.is_active!=="boolean"||!date(v.updated_at))return null;
  const state={...base,is_active:v.is_active,updated_at:v.updated_at};
  if(kind==="sources")return str(v.provider,40)?{...state,provider:v.provider}:null;
  if(kind==="destinations")return str(v.url,2048)&&["legacy","standard"].includes(String(v.signing_protocol))?
    {...state,url:v.url,signing_protocol:v.signing_protocol as "legacy"|"standard"}:null;
  if(!testingId(v.source_id)||!testingId(v.destination_id)||!str(v.event_pattern,160)||
    !record(v.conditions)||!["envelope","raw","mapped"].includes(String(v.payload_format))||!record(v.field_map)||
    (v.is_source_default!==undefined&&typeof v.is_source_default!=="boolean")||
    (v.is_source_default===true&&(v.event_pattern!=="*"||Object.keys(v.conditions).length||v.payload_format!=="envelope"||Object.keys(v.field_map).length)))return null;
  return {...state,source_id:v.source_id,destination_id:v.destination_id,event_pattern:v.event_pattern,
    conditions:v.conditions,payload_format:String(v.payload_format),field_map:v.field_map,
    is_source_default:v.is_source_default===true};
}
export function inventory(v:unknown,workspace:string,project:string):Inventory|null{
  if(!record(v)||v.project_id!==project||v.account_id!==workspace||v.environment!=="testing"||
    !Array.isArray(v.providers)||v.providers.length>250||v.providers.some(p=>!str(p,40))||
    !Array.isArray(v.key_scopes)||v.key_scopes.some(s=>!scopeOptions.includes(s))||
    typeof v.can_manage!=="boolean"||typeof v.can_manage_keys!=="boolean")return null;
  const policy=record(v.connection_count_policy)&&v.connection_count_policy.unlimited===true&&
    v.connection_count_policy.commercial_limit===null&&v.connection_count_policy.default_forwarding===true&&
    v.connection_count_policy.simulation_only===true;
  const sets:Record<Kind,Resource[]>={sources:[],destinations:[],routes:[],keys:[]};
  for(const kind of kinds){
    const rows=v[kind];if(!Array.isArray(rows)||rows.length>(kind==="sources"?1024:kind==="routes"?(policy?1124:100):25))return null;
    const parsed=rows.map(row=>resource(row,project,kind));
    if(parsed.some(row=>!row)||new Set(parsed.map(row=>row?.id)).size!==parsed.length)return null;
    sets[kind]=parsed as Resource[];
  }
  const defaults=sets.routes.filter(route=>route.is_source_default);
  if((defaults.length&&!policy)||new Set(defaults.map(route=>route.source_id)).size!==defaults.length||
    sets.routes.length-defaults.length>100||
    sets.routes.some(route=>!sets.sources.some(s=>s.id===route.source_id)||!sets.destinations.some(d=>d.id===route.destination_id)))return null;
  return {project_id:project,account_id:workspace,environment:"testing",providers:v.providers,key_scopes:v.key_scopes,
    can_manage:v.can_manage,can_manage_keys:v.can_manage_keys,...sets,
    ...(policy?{connection_count_policy:{unlimited:true,commercial_limit:null,default_forwarding:true,simulation_only:true}}:{})};
}
export type RecoveryKind="retry"|"manual"|"auto_recovery"|"auto_sweep";
export const recoveryKinds:RecoveryKind[]=["retry","manual","auto_recovery","auto_sweep"];
const statuses=[200,202,400,401,429,500,503], retryable=[429,500,503];
export type RecoveryAttempt={id:string;kind:RecoveryKind;http_status:number;submitted_at:string;recovery_evidence:string|null};
export type RecoveryState={latest_http_status:number;status:string;retry_count:number;manual_count:number;attempts:RecoveryAttempt[]};
export type RecoveryPolicy={plan:"free"|"flex"|"team";max_retries:number;max_manual:number;max_auto_per_event:number;auto_triggers:string[]};
export function recoveryPolicy(v:unknown):RecoveryPolicy|null{
  if(!record(v)||!["free","flex","team"].includes(String(v.plan))||v.max_retries!==5||v.max_manual!==20||
     v.max_auto_per_event!==(v.plan==="team"?10:v.plan==="flex"?3:0)||!Array.isArray(v.auto_triggers)||
     JSON.stringify(v.auto_triggers)!==JSON.stringify(v.plan==="team"?["successful_delivery","scheduled_sweeps"]:v.plan==="flex"?["successful_delivery"]:[]))return null;
  return {plan:v.plan as RecoveryPolicy["plan"],max_retries:5,max_manual:20,max_auto_per_event:v.max_auto_per_event as number,auto_triggers:v.auto_triggers};
}
export function recoveryState(v:unknown,expires:string,initialStatus?:number):RecoveryState|null{
  if(!record(v)||typeof v.latest_http_status!=="number"||!statuses.includes(v.latest_http_status)||
     !Array.isArray(v.attempts)||v.attempts.length>35)return null;
  const attempts:RecoveryAttempt[]=[];
  for(const row of v.attempts){
    if(!record(row)||!testingId(row.id)||!recoveryKinds.includes(row.kind as RecoveryKind)||
       typeof row.http_status!=="number"||!statuses.includes(row.http_status)||!date(row.submitted_at)||
       Date.parse(row.submitted_at)>=Date.parse(expires)||Date.parse(row.submitted_at)<Date.parse(expires)-48*3600000||
       (row.kind==="auto_recovery"?!testingId(row.recovery_evidence):row.recovery_evidence!==null))return null;
    attempts.push({id:row.id,kind:row.kind as RecoveryKind,http_status:row.http_status,submitted_at:row.submitted_at,recovery_evidence:row.recovery_evidence as string|null});
  }
  const retries=attempts.filter(a=>a.kind==="retry").length,manual=attempts.filter(a=>a.kind==="manual").length;
  const automatic=attempts.length-retries-manual;
  const latest=v.latest_http_status,expected=latest<300?"simulated_delivered":retryable.includes(latest)&&retries<5?"simulated_retrying":"simulated_failed";
  if(retries>5||manual>20||automatic>10||v.retry_count!==retries||v.manual_count!==manual||
     new Set(attempts.map(a=>a.id)).size!==attempts.length||v.status!==expected||
     (attempts.length?attempts.at(-1)?.http_status!==latest:initialStatus!==undefined&&initialStatus!==latest)||
     attempts.some((a,i)=>i>0&&Date.parse(a.submitted_at)<Date.parse(attempts[i-1].submitted_at)))return null;
  return {latest_http_status:latest,status:expected,retry_count:retries,manual_count:manual,attempts};
}
export function recoveryResult(v:unknown,project:string,delivery:string){
  if(!record(v)||v.project_id!==project||v.delivery_id!==delivery||v.environment!=="testing"||
     v.network_sent!==false||typeof v.already_recorded!=="boolean"||!date(v.expires_at))return null;
  const state=recoveryState(v,v.expires_at);return state?{...state,project_id:project,delivery_id:delivery,environment:"testing",network_sent:false,already_recorded:v.already_recorded,expires_at:v.expires_at}:null;
}
export type Outcome={id:string;destination_id:string;destination_name:string;route_id:string|null;http_status:number;status:string;body_digest:string;body_size:number;recovery?:RecoveryState};
export type Receipt={id:string;project_id:string;environment:"testing";status:"simulated";event_type:string;source_id:string|null;submitted_at:string;expires_at:string;deliveries:Outcome[]};
export function receipt(v:unknown,project:string):Receipt|null{
  if(!record(v)||!testingId(v.id)||v.project_id!==project||v.environment!=="testing"||v.status!=="simulated"||
    !str(v.event_type,160)||v.source_id!==null&&!testingId(v.source_id)||!date(v.submitted_at)||!date(v.expires_at)||
    Date.parse(v.expires_at)-Date.parse(v.submitted_at)!==48*3600000||!Array.isArray(v.deliveries)||v.deliveries.length>10)return null;
  const outcomes=v.deliveries.map(d=>{
    if(!record(d)||!testingId(d.id)||!testingId(d.destination_id)||!str(d.destination_name,100)||
      d.route_id!==null&&!testingId(d.route_id)||typeof d.http_status!=="number"||![200,202,400,401,429,500,503].includes(d.http_status)||
      !["simulated_delivered","simulated_retrying","simulated_failed"].includes(String(d.status))||
      !str(d.body_digest,64)||!/^[a-f0-9]{64}$/.test(d.body_digest)||typeof d.body_size!=="number"||!Number.isInteger(d.body_size)||d.body_size<0||d.body_size>65536)return null;
    const expected=d.http_status<300?"simulated_delivered":[429,500,503].includes(d.http_status)?"simulated_retrying":"simulated_failed";
    if(d.status!==expected)return null;
    const recovery=d.recovery===undefined?undefined:recoveryState(d.recovery,String(v.expires_at),d.http_status);
    if(recovery===null)return null;
    return {id:d.id,destination_id:d.destination_id,destination_name:d.destination_name,route_id:d.route_id,
      http_status:d.http_status,status:expected,body_digest:d.body_digest,body_size:d.body_size,...(recovery?{recovery}:{})};
  });
  if(outcomes.some(d=>!d)||new Set(outcomes.map(d=>d?.destination_id)).size!==outcomes.length)return null;
  return {id:v.id,project_id:project,environment:"testing",status:"simulated",event_type:v.event_type,source_id:v.source_id,
    submitted_at:v.submitted_at,expires_at:v.expires_at,deliveries:outcomes as Outcome[]};
}
export type Preview={destination_id:string;headers:Record<string,string>;body:string;network_sent:false};
export function eventResult(v:unknown,project:string):{receipt:Receipt;preview:Preview[];already_recorded:boolean}|null{
  if(!record(v)||!Array.isArray(v.preview)||v.preview.length>10||typeof v.already_recorded!=="boolean")return null;
  const saved=receipt(v.receipt,project);if(!saved)return null;
  let bytes=0;
  const previews=v.preview.map(p=>{
    if(!record(p)||!testingId(p.destination_id)||!saved.deliveries.some(d=>d.destination_id===p.destination_id)||
      p.network_sent!==false||!record(p.headers)||!str(p.body,65536))return null;
    bytes+=new TextEncoder().encode(p.body).byteLength;
    const names=Object.keys(p.headers).sort().join(",");
    if(!["X-Webhook-Signature,X-Webhook-Timestamp","webhook-id,webhook-signature,webhook-timestamp"].includes(names)||
      Object.values(p.headers).some(x=>!str(x,256)))return null;
    return {destination_id:p.destination_id,headers:p.headers as Record<string,string>,body:p.body,network_sent:false as const};
  });
  if(bytes>65536||previews.some(p=>!p)||new Set(previews.map(p=>p?.destination_id)).size!==previews.length||
    (v.already_recorded?previews.length!==0:previews.length!==saved.deliveries.length))return null;
  return {receipt:saved,preview:previews as Preview[],already_recorded:v.already_recorded};
}
