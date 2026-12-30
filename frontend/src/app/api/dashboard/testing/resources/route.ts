import {NextRequest,NextResponse} from "next/server";
import {djangoFetch} from "@/lib/backend";
import {sessionToken,validRequestOrigin} from "@/lib/session";
import {eventResult,inventory,kinds,receipt,record,resource,testingId,recoveryResult,recoveryPolicy,recoveryKinds,type Kind,type RecoveryKind} from "@/lib/testing-resources";
const headers={"Cache-Control":"private, no-store"};
const result=(data:unknown,status=200)=>NextResponse.json(data,{status,headers});
const fail=(status:number)=>result({detail:"Testing-only resource operation could not be confirmed."},[400,401,403,404,409,410,429].includes(status)?status:503);
const base=(workspace:string,project:string)=>`/control/v2/testing/workspaces/${workspace}/projects/${project}/`;
async function bounded(request:NextRequest){
  if(!request.body||!/^application\/json(?:;|$)/i.test(request.headers.get("content-type")??""))return null;
  const reader=request.body.getReader();const chunks:Uint8Array[]=[];let size=0;
  try{
    for(;;){const {done,value}=await reader.read();if(done)break;size+=value.byteLength;if(size>65536){await reader.cancel();return null;}chunks.push(value);}
    const bytes=new Uint8Array(size);let offset=0;for(const chunk of chunks){bytes.set(chunk,offset);offset+=chunk.byteLength;}
    return JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(bytes));
  }catch{return null;}
}
export async function GET(request:NextRequest){
  const token=await sessionToken();if(!token)return fail(401);
  const q=request.nextUrl.searchParams,workspace=q.get("workspace"),project=q.get("project"),section=q.get("section"),after=q.get("after");
  if(!testingId(workspace)||!testingId(project)||!["resources","events"].includes(section??"")||
     [...q.keys()].some(k=>!["workspace","project","section","after"].includes(k)||q.getAll(k).length!==1)||
     after!==null&&(section!=="events"||!testingId(after)))return fail(400);
  try{
    const response=await djangoFetch(base(workspace,project)+section+"/"+(after?"?after="+after:""),{signal:AbortSignal.timeout(5000)},token);
    if(!response.ok)return fail(response.status);
    const raw:unknown=await response.json();
    if(section==="resources"){const parsed=inventory(raw,workspace,project);return parsed?result(parsed):fail(503);}
    if(!record(raw)||!Array.isArray(raw.results)||raw.results.length>50||raw.next_after!==null&&!testingId(raw.next_after))return fail(503);
    const rows=raw.results.map(row=>receipt(row,project));
    if(rows.some(row=>!row)||new Set(rows.map(r=>r?.id)).size!==rows.length||
      raw.next_after!==null&&rows.at(-1)?.id!==raw.next_after)return fail(503);
    const policy=raw.recovery_policy===undefined?undefined:recoveryPolicy(raw.recovery_policy);
    if(policy===null)return fail(503);
    return result({results:rows,next_after:raw.next_after,...(policy?{recovery_policy:policy}:{})});
  }catch{return fail(503);}
}
const fields:Record<Kind,string[]>={sources:["name","provider","is_active"],destinations:["name","url","signing_protocol","is_active"],routes:["source_id","destination_id","event_pattern","conditions","payload_format","field_map","is_active","source_default"],keys:["name","scopes","expires_days"]};
export async function POST(request:NextRequest){
  if(!validRequestOrigin(request))return fail(403);
  const token=await sessionToken();if(!token)return fail(401);
  if(request.nextUrl.searchParams.size)return fail(400);
  const data:unknown=await bounded(request);
  if(!record(data)||!testingId(data.workspace_id)||!testingId(data.project_id)||!record(data.fields))return fail(400);
  const project=data.project_id,payload=data.fields,action=data.action;
  const root=base(data.workspace_id,project);
  try{
    if(action==="recover"){
      if(!testingId(data.id)||Object.keys(data).some(k=>!["action","workspace_id","project_id","id","fields"].includes(k))||
         Object.keys(payload).some(k=>!["request_id","kind","http_status","recovery_evidence"].includes(k))||
         !testingId(payload.request_id)||!recoveryKinds.includes(payload.kind as RecoveryKind)||
         typeof payload.http_status!=="number"||![200,202,400,401,429,500,503].includes(payload.http_status)||
         (payload.kind==="auto_recovery"?!testingId(payload.recovery_evidence):payload.recovery_evidence!==undefined))return fail(400);
      const response=await djangoFetch(root+"recovery/"+data.id+"/",{method:"POST",body:JSON.stringify(payload),signal:AbortSignal.timeout(10000)},token);
      if(![200,201].includes(response.status))return fail(response.status);
      const parsed=recoveryResult(await response.json(),project,data.id);return parsed?result(parsed,response.status):fail(503);
    }
    if(action==="run"||action==="studio-run"){
      const studio=action==="studio-run";
      if((studio&&!testingId(data.studio_actor))||
         Object.keys(data).some(k=>!["action","workspace_id","project_id","fields",...(studio?["studio_actor"]:[])].includes(k))||
         Object.keys(payload).some(k=>!["request_id","source_id","destination_id","event_type","payload","http_status"].includes(k))||
         !testingId(payload.request_id)||!Boolean(testingId(payload.source_id)&&!payload.destination_id||testingId(payload.destination_id)&&!payload.source_id)||
         typeof payload.event_type!=="string"||payload.event_type.length>160||!record(payload.payload))return fail(400);
      const scope=studio?{"X-Hookstride-Studio-Actor":String(data.studio_actor),
        "X-Hookstride-Studio-Workspace":data.workspace_id,"X-Hookstride-Project-Environment":"v1:testing"}:undefined;
      const response=await djangoFetch(root+"events/",{method:"POST",headers:scope,body:JSON.stringify(payload),signal:AbortSignal.timeout(10000)},token);
      if(![200,201].includes(response.status))return fail(response.status);
      const parsed=eventResult(await response.json(),project);return parsed?result(parsed,response.status):fail(503);
    }
    if(!["create","edit","delete","rotate"].includes(String(action))||!kinds.includes(data.kind as Kind)||
       Object.keys(data).some(k=>!["action","workspace_id","project_id","kind","id","fields"].includes(k))||
       action==="create"&&data.id!==undefined||action!=="create"&&!testingId(data.id))return fail(400);
    const kind=data.kind as Kind,id=data.id;
    const allowed=action==="delete"?["confirm_id"]:action==="rotate"?["confirm_id",...(kind==="destinations"?["signing_protocol"]:[])]:fields[kind];
    if(Object.keys(payload).some(k=>!allowed.includes(k))||
      ("source_default" in payload&&typeof payload.source_default!=="boolean")||
      (action==="delete"||action==="rotate")&&payload.confirm_id!==id)return fail(400);
    const url=root+"resources/"+kind+"/"+(action==="create"?"":id+"/"+(action==="rotate"?"rotate/":""));
    const method=action==="edit"?"PATCH":action==="delete"?"DELETE":"POST";
    const response=await djangoFetch(url,{method,body:JSON.stringify(payload),signal:AbortSignal.timeout(10000)},token);
    if(action==="delete"&&response.status===204)return new NextResponse(null,{status:204,headers});
    if(![200,201].includes(response.status))return fail(response.status);
    const raw:unknown=await response.json();
    if(!record(raw))return fail(503);
    const parsed=resource(raw.resource,project,kind);
    const replacement=kind==="keys"&&action==="rotate";
    if(!parsed||action!=="create"&&(replacement?parsed.id===id:parsed.id!==id)||
       action==="delete"&&(kind!=="keys"||!parsed.revoked_at))return fail(503);
    const shouldReveal=(kind==="keys"||kind==="destinations")&&(action==="create"||action==="rotate");
    if(shouldReveal){
      const pattern=kind==="keys"?/^whtest_[a-f0-9]{64}$/:/^whsec_(?:[a-f0-9]{64}|[A-Za-z0-9+/]{43}=)$/;
      if(typeof raw.secret!=="string"||!pattern.test(raw.secret)||
         kind==="keys"&&parsed.masked_key!==raw.secret.slice(0,15)+"…"+raw.secret.slice(-4))return fail(503);
      return result({resource:parsed,secret:raw.secret},response.status);
    }
    return result({resource:parsed},response.status);
  }catch{return fail(503);}
}
