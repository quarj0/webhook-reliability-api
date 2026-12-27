"use client";
import { DashboardDate } from "../dashboard-date";

import { useEffect,useRef,useState,type FormEvent } from "react";
import { Copy, Check, ShieldCheck } from "lucide-react";
import { publicLeafOnly, publicCsrOnly, certificateMatchesReceipt, parseInboundCredential,parseInboundIssue,parseInboundMTLS,type InboundMTLSStatus,type InboundMTLSMetadata,type InboundIssueInput } from "@/lib/inbound-mtls";

const secondary="rounded-lg border border-zinc-700 px-3 py-2 text-xs text-zinc-200 disabled:opacity-50";
const primary="rounded-lg bg-indigo-600 px-3 py-2 text-xs font-medium text-white disabled:opacity-50";
const field="w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-xs text-zinc-100";

function reauthenticate(status:number){
  if(status!==401)return false;
  // Clear scoped state and any one-time credential before authenticating again.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign("/login");return true;
}

export function InboundMTLS({projectId}:{projectId:string}){
  const [status,setStatus]=useState<InboundMTLSStatus|null>(null);
  const [secret,setSecret]=useState("");
  const [certificate,setCertificate]=useState("");
  const [managed,setManaged]=useState(false);
  const [copied,setCopied]=useState(false);
  const [refresh,setRefresh]=useState(0);
  const [busy,setBusy]=useState(true);
  const [error,setError]=useState("");
  const [confirmation,setConfirmation]=useState<string|null>(null);
  const pending=useRef(false),alive=useRef(false);
  const path=`/api/projects/${projectId}/mtls/inbound`;
  useEffect(()=>{
    alive.current=true;const controller=new AbortController();
    fetch(path,{cache:"no-store",credentials:"same-origin",signal:controller.signal})
      .then(async response=>{
        if(!controller.signal.aborted&&reauthenticate(response.status))return;
        const next=response.ok?parseInboundMTLS(await response.json(),projectId):null;
        if(!controller.signal.aborted){setStatus(next);setError(next?"":"Inbound client credential settings are unavailable.");}
      }).catch(()=>{if(!controller.signal.aborted)setError("Inbound client credential settings are unavailable.");})
      .finally(()=>{if(!controller.signal.aborted)setBusy(false);});
    return()=>{alive.current=false;controller.abort();};
  },[path,projectId,refresh]);

  async function mutate(method:"POST"|"DELETE",data?:InboundIssueInput,id?:string){
    if(pending.current||secret)return;pending.current=true;setBusy(true);setError("");
    try{
      const response=await fetch(path+(method==="DELETE"?`/credentials/${id}`:""),{
        method,cache:"no-store",credentials:"same-origin",signal:AbortSignal.timeout(10000),
        ...(data?{headers:{"Content-Type":"application/json"},body:JSON.stringify(data)}:{})
      });
      if(!alive.current||reauthenticate(response.status))return;
      const raw=response.ok?await response.json():null;
      if(!alive.current)return;
      const issue=method==="POST"?parseInboundIssue(raw,!!data&&"csr_pem" in data):null;
      const revoked=method==="DELETE"?parseInboundCredential(raw):null;
      const verifiedIssue=issue&&await certificateMatchesReceipt(issue);
      if(!alive.current)return;
      if(issue&&verifiedIssue&&data&&issue.credential.name===data.name.trim()&&status&&!status.credentials.some(row=>row.id===issue.credential.id)){
        setSecret(issue.token);setCertificate(issue.certificate_pem??"");setCopied(false);
        setStatus(prev=>prev?{...prev,credentials:[issue.credential,...prev.credentials]}:null);
      }else if(revoked&&revoked.id===id&&revoked.revoked_at){
        setStatus(prev=>prev?{...prev,credentials:prev.credentials.map(c=>c.id===id?revoked:c)}:null);
      }else{
        setStatus(null);setError(response.status===403?"Sign in with your authenticator and confirm your workspace’s mTLS entitlement.":"Credential change could not be confirmed. Reopen API Keys & Security to verify status.");
      }
    }catch{if(alive.current){setStatus(null);setError("Credential change could not be confirmed. Reopen API Keys & Security to verify status.");}}
    finally{pending.current=false;if(alive.current){setBusy(false);setConfirmation(null);}}
  }
  function prepare(event:FormEvent<HTMLFormElement>){
    event.preventDefault();if(!status?.entitled||busy||secret)return;
    const form=event.currentTarget;
    const data=new FormData(form);
    const fieldControl=form.elements.namedItem(managed?"csr_pem":"certificate_pem") as HTMLTextAreaElement;
    const valid=managed?publicCsrOnly(fieldControl.value):publicLeafOnly(fieldControl.value);
    const expires_days=Number(data.get("expires_days"));
    if(!valid||!Number.isInteger(expires_days)||expires_days<1||expires_days>(managed?30:365)){
      fieldControl.value="";setError(managed?"Paste only one public certificate signing request (CSR), with expiry up to 30 days. Keep your private key on your device.":"Paste only one public client certificate. Keep your private key on your device.");return;
    }
    const name=String(data.get("name")??"");
    const payload:InboundIssueInput=managed?{name,csr_pem:fieldControl.value,expires_days}:{name,certificate_pem:fieldControl.value,expires_days};
    fieldControl.value="";void mutate("POST",payload);
  }
  const revoke=(credential:InboundMTLSMetadata)=>setConfirmation(credential.id);
  return <section className="rounded-xl border border-zinc-800 bg-[#111113] p-4 space-y-4" aria-label="Inbound mutual TLS">
    <div className="flex items-center gap-2"><ShieldCheck className="h-4 w-4 text-indigo-300"/><h3 className="text-sm font-semibold text-zinc-100">Inbound client authentication (mTLS)</h3></div>
    <p className="text-xs text-zinc-400">Prepare a client-authentication certificate and separate send-only credential for a dedicated mutual TLS endpoint. This does not activate the listener. Never upload the client private key here.</p>
    {status&&<>
      {!status.entitled&&<p className="text-xs text-zinc-400">An active Flex, Team or eligible Custom plan is required to prepare new client credentials.</p>}
      {status.credentials.length===0&&<p className="text-xs text-zinc-400">No inbound client credentials prepared.</p>}
      {status.credentials.map(credential=><div key={credential.id} className="rounded-lg border border-zinc-800 p-3 space-y-2">
        <p className="text-xs text-zinc-100 font-medium">{credential.name} · {credential.revoked_at?"Revoked":new Date(credential.expires_at)<=new Date()?"Expired":"Prepared"}</p>
        <p className="font-mono text-xs text-zinc-400">{credential.masked_key}</p>
        <p className="text-xs break-all text-zinc-400">Certificate SHA-256: {credential.certificate_fingerprint}</p>
        <p className="text-xs text-zinc-400">Expires <DashboardDate value={credential.expires_at}/></p>
        {!credential.revoked_at&&<div className="flex gap-2 justify-end">
          {confirmation===credential.id?<><button type="button" disabled={busy||!!secret} className={secondary} onClick={()=>setConfirmation(null)}>Cancel</button><button type="button" disabled={busy||!!secret} className={secondary} onClick={()=>void mutate("DELETE",undefined,credential.id)}>Confirm revocation</button></>:<button type="button" disabled={busy||!!secret} className={secondary} onClick={()=>revoke(credential)}>Revoke credential</button>}
        </div>}
      </div>)}
      {status.entitled&&<form onSubmit={prepare} className="space-y-3">
        <label className="block text-xs text-zinc-400 space-y-1">Credential name<input name="name" maxLength={100} required className={field} disabled={busy||!!secret}/></label>
        <fieldset disabled={busy||!!secret} className="space-y-2"><legend className="text-xs text-zinc-400">Certificate method</legend>
          <label className="flex items-center gap-2 text-xs text-zinc-200"><input type="radio" name="certificate_method" checked={!managed} onChange={()=>setManaged(false)}/> Import existing public certificate</label>
          <label className="flex items-center gap-2 text-xs text-zinc-200"><input type="radio" name="certificate_method" checked={managed} onChange={()=>setManaged(true)}/> Request a Hookstride-signed certificate (public CSR)</label>
        </fieldset>
        {managed?<p className="text-xs text-zinc-400">Generate your key and public CSR locally. The managed issuer must be available to sign it. This does not activate the dedicated listener.</p>:null}
        <label className="block text-xs text-zinc-400 space-y-1">{managed?"Public certificate signing request (PEM)":"Public client-authentication leaf certificate (PEM)"}<textarea key={managed?"csr":"leaf"} name={managed?"csr_pem":"certificate_pem"} required maxLength={managed?16384:65536} rows={3} spellCheck={false} autoComplete="off" className={field} disabled={busy||!!secret}/></label>
        <label className="block text-xs text-zinc-400 space-y-1">Expires in days<input key={managed?"csr-expiry":"leaf-expiry"} name="expires_days" type="number" min={1} max={managed?30:365} defaultValue={managed?30:90} required className={field} disabled={busy||!!secret}/></label>
        <button className={primary} type="submit" disabled={busy||!!secret}>Prepare inbound credential</button>
      </form>}
    </>}
    {secret&&<div role="dialog" aria-modal="true" aria-label="One-time inbound credential" className="rounded-lg border border-indigo-700 bg-indigo-950/20 p-3 space-y-3">
      <p className="text-xs text-zinc-100">Copy this send-only token now. It cannot be revealed again and is not yet usable until the dedicated listener is commissioned.</p>
      <code className="break-all text-xs text-zinc-100">{secret}</code>
      {certificate&&<div className="space-y-2"><p className="text-xs text-zinc-300">Your signed public client certificate. Save it with the private key you generated locally.</p><pre className="max-h-32 overflow-auto whitespace-pre-wrap break-all text-xs text-zinc-200">{certificate}</pre><button type="button" className={secondary} onClick={()=>{const url=URL.createObjectURL(new Blob([certificate],{type:"application/x-pem-file"}));const link=document.createElement("a");link.href=url;link.download="hookstride-client-certificate.pem";link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}}>Download public certificate</button></div>}
      <div className="flex gap-2 justify-end"><button className={secondary} type="button" onClick={()=>void navigator.clipboard.writeText(secret).then(()=>setCopied(true)).catch(()=>setCopied(false))}>{copied?<Check className="w-3 h-3"/>:<Copy className="w-3 h-3"/>} {copied?"Copied":"Copy token"}</button><button className={secondary} type="button" onClick={()=>{setSecret("");setCertificate("");setCopied(false);}}>Done</button></div>
    </div>}
    {busy&&<p className="text-xs text-zinc-400"><span role="status" aria-label="Checking credentials" className="block h-4 w-48 rounded bg-zinc-800 motion-safe:animate-pulse"/></p>}{error&&<p role="alert" className="text-xs text-rose-300">{error} {!status&&!busy&&<button type="button" className="text-indigo-300 underline" onClick={()=>{setBusy(true);setError("");setRefresh(n=>n+1);}}>Check again</button>}</p>}
  </section>;
}
