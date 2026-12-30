import { NextRequest, NextResponse } from "next/server";
import { djangoFetch } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const offset = /^(0|[1-9][0-9]{0,19})$/;
const rawToken = /^whpc_[a-f0-9]{64}$/;
const headers = {"Cache-Control":"private, no-store"};
type Row = Record<string, unknown>;
const row = (v:unknown):v is Row => !!v && typeof v === "object" && !Array.isArray(v);
const id = (v:unknown):v is string => typeof v === "string" && uuid.test(v);
const text = (v:unknown):v is string => typeof v === "string";
const position = (v:unknown):v is string => text(v) && offset.test(v);
const bool = (v:unknown):v is boolean => typeof v === "boolean";
const reply = (data:unknown,status=200) => NextResponse.json(data,{status,headers});
const fail = (status:number) => reply({detail:status===404?"Polling stream or consumer unavailable.":status===409?"Polling capacity reached or credential changed.":status===403?"Permission denied.":"Polling operation unavailable."},[400,401,403,404,409,429].includes(status)?status:503);
const date = (v:unknown):v is string => text(v) && Number.isFinite(Date.parse(v));
const nullableDate = (v:unknown) => v===null || date(v);

function group(v:unknown) {
  if (!row(v)||!id(v.id)||!text(v.name)||!position(v.acknowledged_position)||!position(v.delivered_position)||
      !position(v.retained_backlog)||!position(v.lag)||!bool(v.retention_gap)||!date(v.created_at)||
      !(v.oldest_unacknowledged_age_seconds===null||(typeof v.oldest_unacknowledged_age_seconds==="number"&&
        Number.isSafeInteger(v.oldest_unacknowledged_age_seconds)&&v.oldest_unacknowledged_age_seconds>=0))||
      !nullableDate(v.last_fetch_at)||!nullableDate(v.last_ack_at)) return null;
  return {id:v.id,name:v.name,acknowledged_position:v.acknowledged_position,delivered_position:v.delivered_position,
    retained_backlog:v.retained_backlog,lag:v.lag,oldest_unacknowledged_age_seconds:v.oldest_unacknowledged_age_seconds,retention_gap:v.retention_gap,created_at:v.created_at,last_fetch_at:v.last_fetch_at,last_ack_at:v.last_ack_at};
}
function inventory(v:unknown) {
  if (!row(v)||![1,3,10].includes(Number(v.group_limit))||typeof v.group_limit!=="number"||
      typeof v.group_count!=="number"||!Number.isSafeInteger(v.group_count)||v.group_count<0||
      !position(v.retained_from)||!position(v.next_position)||!Array.isArray(v.groups)) return null;
  const groups=v.groups.map(group);
  if (groups.some(g=>g===null)||groups.length!==v.group_count) return null;
  return {group_limit:v.group_limit,group_count:v.group_count,retained_from:v.retained_from,next_position:v.next_position,groups};
}
function credential(v:unknown,issued:boolean) {
  if (!row(v)||!id(v.id)||!text(v.prefix)||!/^whpc_[a-f0-9]{8}\.\.\.[a-f0-9]{4}$/.test(v.prefix)||
      !bool(v.allow_read)||!bool(v.allow_ack)||!date(v.expires_at)) return null;
  const safe={id:v.id,prefix:v.prefix,allow_read:v.allow_read,allow_ack:v.allow_ack,expires_at:v.expires_at};
  if (issued) return text(v.token)&&rawToken.test(v.token)?{...safe,token:v.token}:null;
  if (!date(v.created_at)||!nullableDate(v.revoked_at)||"token" in v) return null;
  return {...safe,created_at:v.created_at,revoked_at:v.revoked_at};
}
function base(project:string,destination:string) {
  return "/control/v2/projects/"+project+"/destinations/"+destination+"/polling/consumers/";
}

export async function GET(request:NextRequest) {
  const token=await sessionToken();
  if (!token) return fail(401);
  const q=request.nextUrl.searchParams;
  if ([...q.keys()].some(k=>!["project","destination","consumer","cursor"].includes(k)||q.getAll(k).length!==1)) return fail(400);
  const project=q.get("project"),destination=q.get("destination"),consumer=q.get("consumer"),cursor=q.get("cursor");
  if (!id(project)||!id(destination)||(consumer!==null&&!id(consumer))||(cursor!==null&&(!id(cursor)||!consumer))) return fail(400);
  const path=base(project,destination)+(consumer?consumer+"/credentials/?page_size=25"+(cursor?"&cursor="+cursor:""):"");
  try {
    const response=await djangoFetch(path,{signal:AbortSignal.timeout(5000)},token);
    if (response.status!==200) return fail(response.status);
    const data:unknown=await response.json();
    if (!consumer) {
      const safe=inventory(data);
      return safe?reply(safe):fail(502);
    }
    if (!row(data)||!Array.isArray(data.results)||!(data.next_cursor===null||id(data.next_cursor))) return fail(502);
    const results=data.results.map(v=>credential(v,false));
    return results.some(v=>v===null)?fail(502):reply({results,next_cursor:data.next_cursor});
  } catch {return fail(503);}
}

export async function POST(request:NextRequest) {
  if (!validRequestOrigin(request)) return fail(403);
  const token=await sessionToken();
  if (!token) return fail(401);
  const body:unknown=await request.json().catch(()=>null);
  if (!row(body)||!id(body.project)||!id(body.destination)||!text(body.action)) return fail(400);
  const {project,destination,action}=body;
  const common=["project","destination","action"];
  const extra:Record<string,string[]>={"create-group":["name"],"delete-group":["consumer","confirmation_name"],
    issue:["consumer","allow_read","allow_ack","expires_days"],rotate:["consumer","credential","expires_days"],revoke:["consumer","credential"]};
  if (!Object.hasOwn(extra,action)||Object.keys(body).some(k=>![...common,...extra[action]].includes(k))) return fail(400);
  if (action!=="create-group"&&!id(body.consumer)) return fail(400);
  if (["rotate","revoke"].includes(action)&&!id(body.credential)) return fail(400);
  let path=base(project,destination), method="POST", payload:Row={}, expected=201;
  if (action==="create-group") {
    if (!text(body.name)||!body.name.trim()||body.name!==body.name.trim()||body.name.length>120) return fail(400);
    payload={name:body.name};
  } else {
    path+=body.consumer+"/";
    if (action==="delete-group") {
      if (!text(body.confirmation_name)||!body.confirmation_name||body.confirmation_name.length>120) return fail(400);
      method="DELETE";payload={confirmation_name:body.confirmation_name};expected=204;
    } else {
      path+="credentials/";
      if (action==="issue"||action==="rotate") {
        if (typeof body.expires_days!=="number"||!Number.isSafeInteger(body.expires_days)||body.expires_days<1||body.expires_days>365) return fail(400);
        payload={expires_days:body.expires_days};
      }
      if (action==="issue") {
        if (body.allow_read!==true||!bool(body.allow_ack)) return fail(400);
        payload={...payload,allow_read:body.allow_read,allow_ack:body.allow_ack};
      } else if (action==="rotate") {
        path+=body.credential+"/rotate/";
      } else {
        path+=body.credential+"/revoke/";expected=204;
      }
    }
  }
  try {
    const response=await djangoFetch(path,{method,body:JSON.stringify(payload),signal:AbortSignal.timeout(10000)},token);
    if (response.status!==expected) return fail(response.status);
    if (expected===204) return new NextResponse(null,{status:204,headers});
    const data:unknown=await response.json();
    if (action==="create-group") return row(data)&&id(data.id)?reply({id:data.id},201):fail(502);
    const safe=credential(data,true);
    return safe?reply(safe,201):fail(502);
  } catch {return fail(503);}
}
