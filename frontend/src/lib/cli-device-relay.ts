import "server-only";
import {NextResponse} from "next/server";
import {djangoFetch} from "@/lib/backend";
import {sessionToken,validRequestOrigin} from "@/lib/session";
import {parseCliDecision,parseCliInspectInput,parseCliInspection} from "@/lib/cli-device";

const headers={"Cache-Control":"private, no-store","Referrer-Policy":"no-referrer"};
const reply=(body:unknown,status:number)=>NextResponse.json(body,{status,headers});
const unavailable=()=>reply({detail:"Device authorization unavailable. Check your CLI and start again if necessary."},503);
async function body(request:Request):Promise<unknown>{
  if(!request.body||!/^application\/json(?:;|$)/i.test(request.headers.get("content-type")??""))return null;
  const reader=request.body.getReader();
  try{
    const chunks:Uint8Array[]=[];let size=0;
    for(;;){const {done,value}=await reader.read();if(done)break;size+=value.byteLength;
      if(size>2048){await reader.cancel();return null;}chunks.push(value);}
    const combined=new Uint8Array(size);let offset=0;
    for(const chunk of chunks){combined.set(chunk,offset);offset+=chunk.byteLength;}
    return JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(combined));
  }catch{return null;}
}
function denied(status:number){
  if(status===401)return reply({detail:"Sign in again."},401);
  if(status===403)return reply({detail:"Use a fresh sign-in with your authenticator. Restart the CLI request if the session changed."},403);
  if(status===400||status===404||status===409||status===410)return reply({detail:"The code is unavailable. Check your CLI and request a new code if needed."},400);
  if(status===429)return reply({detail:"Too many requests. Wait before trying again."},429);
  return unavailable();
}
export async function relayCliDevice(request:Request,operation:"inspect"|"decide"){
  if(!validRequestOrigin(request))return reply({detail:"Invalid origin."},403);
  const token=await sessionToken();
  if(!token)return denied(401);
  // SAML and management credentials are not interactive regular Dashboard
  // sessions for this operation; Django independently proves session+MFA+scope.
  if(!token.startsWith("whrctl_"))return denied(403);
  const value=await body(request);
  const input=operation==="inspect"?parseCliInspectInput(value):parseCliDecision(value);
  if(!input)return reply({detail:"Invalid authorization request."},400);
  try{
    const response=await djangoFetch("/control/v2/auth/cli/device/"+operation+"/",{method:"POST",body:JSON.stringify(input),signal:AbortSignal.timeout(7000)},token);
    if(operation==="inspect"&&response.status===200){
      const parsed=parseCliInspection(await response.json(),input.user_code);
      return parsed?reply(parsed,200):unavailable();
    }
    if(operation==="decide"&&response.status===204)return new Response(null,{status:204,headers});
    return denied(response.status);
  }catch{return unavailable();}
}
