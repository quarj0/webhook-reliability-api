import { NextResponse } from "next/server";
import { djangoFetch } from "@/lib/backend";
import { publicLeafOnly, publicCsrOnly, certificateMatchesReceipt, parseInboundCredential, parseInboundIssue, parseInboundMTLS, validMTLSId } from "@/lib/inbound-mtls";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const headers = { "Cache-Control": "private, no-store" };
const result = (body: unknown,status=200) => NextResponse.json(body,{status,headers});
const denied = (status: number) => result({detail:
  status===401 ? "Sign in again." :
  status===403 ? "An authorized workspace administrator with a recent authenticator session is required." :
  status===404 ? "Inbound certificate settings are unavailable." :
  status===400 ? "Provide a valid public client certificate or CSR, name and expiry." :
  "Credential confirmation is unavailable. Reload its status before retrying."
},[400,401,403,404,409,429].includes(status)?status:503);

async function input(request: Request) {
  if (!request.body || !/^application\/json(?:;|$)/i.test(request.headers.get("content-type") ?? "")) return null;
  const reader=request.body.getReader();const chunks:Uint8Array[]=[];let size=0;
  try {
    for (;;) {
      const {done,value}=await reader.read();if(done)break;
      size+=value.byteLength;if(size>128*1024){await reader.cancel();return null;}chunks.push(value);
    }
    const bytes=new Uint8Array(size);let offset=0;for(const chunk of chunks){bytes.set(chunk,offset);offset+=chunk.byteLength;}
    const data:unknown=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(bytes));
    if(!data||typeof data!=="object"||Array.isArray(data)) return null;
    const v=data as Record<string,unknown>;
    if(Object.keys(v).length!==3||typeof v.name!=="string"||!v.name.trim()||v.name.length>100||
       typeof v.expires_days!=="number"||!Number.isInteger(v.expires_days)||v.expires_days<1)return null;
    const name=v.name.trim(),expires_days=v.expires_days;
    if(Object.hasOwn(v,"certificate_pem")&&!Object.hasOwn(v,"csr_pem")&&typeof v.certificate_pem==="string"&&
       publicLeafOnly(v.certificate_pem)&&v.certificate_pem.length<=65536&&expires_days<=365)
       return {name,certificate_pem:v.certificate_pem,expires_days};
    if(Object.hasOwn(v,"csr_pem")&&!Object.hasOwn(v,"certificate_pem")&&typeof v.csr_pem==="string"&&
       publicCsrOnly(v.csr_pem)&&expires_days<=30)return {name,csr_pem:v.csr_pem,expires_days};
    return null;
  }catch{return null;}
}

export async function relayInbound(request:Request,projectId:string,method:"GET"|"POST"|"DELETE",credentialId?:string){
  if(method!=="GET"&&!validRequestOrigin(request))return denied(403);
  const token=await sessionToken();if(!token)return denied(401);
  if(!validMTLSId(projectId)||method==="DELETE"&&!validMTLSId(credentialId))return denied(404);
  try {
    const inventory=await djangoFetch("/control/v2/projects/?environment=production",{signal:AbortSignal.timeout(5000)},token);
    if(!inventory.ok)return denied(inventory.status);
    const projects:unknown=await inventory.json();
    if(!Array.isArray(projects))return denied(503);
    const matches=projects.filter(p=>p&&p.id===projectId&&p.is_active===true&&p.environment==="production"&&validMTLSId(p.account_id));
    if(matches.length!==1)return denied(404);
    if(!["owner","admin"].includes(matches[0].role))return denied(403);
    const path=`/control/v2/projects/${projectId}/mtls/inbound/`;
    const data=method==="POST"?await input(request):null;
    if(method==="POST"&&!data)return denied(400);
    const response=await djangoFetch(path+(method==="DELETE"?`credentials/${credentialId}/`:""),{
      method,signal:AbortSignal.timeout(8000),...(data?{body:JSON.stringify(data)}:{})
    },token);
    if(response.status!==(method==="POST"?201:200))return denied(response.status);
    const raw=await response.json();
    if(method==="POST"){
      const managed=!!data&&"csr_pem" in data;
      const parsed=parseInboundIssue(raw,managed);
      return parsed&&data&&parsed.credential.name===data.name&&
        (!managed||Date.parse(parsed.credential.expires_at)-Date.parse(parsed.credential.created_at)<=data.expires_days*86400000)&&
        await certificateMatchesReceipt(parsed)?result(parsed,201):denied(503);
    }
    if(method==="DELETE"){const parsed=parseInboundCredential(raw);return parsed&&parsed.id===credentialId&&parsed.revoked_at?result(parsed):denied(503);}
    const parsed=parseInboundMTLS(raw,projectId);return parsed?result(parsed):denied(503);
  }catch{return denied(503);}
}
