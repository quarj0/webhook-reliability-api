"use client";
import "../../login/hs-auth.css";
import Link from "next/link";
import {useEffect,useRef,useState,type FormEvent} from "react";
import {parseCliInspection,validCliCode,type CliInspection,type CliDecision} from "@/lib/cli-device";
import {DashboardDate} from "@/components/dashboard-date";

const signin="/login?next=%2Fcli%2Fauthorize";
type Phase="code"|"confirm"|"approved"|"denied"|"uncertain";
const failure=(status:number)=>{
  if(status===401)return "Sign in again to authorize this CLI.";
  if(status===403)return "Sign in again with your authenticator. If you changed sessions, restart the CLI authorization request.";
  if(status===429)return "Too many requests. Wait before trying again.";
  if(status===400)return "That code is unavailable. Check your terminal or request a new code.";
  return "Authorization could not be confirmed. Check your terminal before starting again.";
};

export default function CliAuthorize({signedIn}:{signedIn:boolean}){
  const [phase,setPhase]=useState<Phase>("code");
  const [code,setCode]=useState("");
  const [inspection,setInspection]=useState<CliInspection|null>(null);
  const [workspace,setWorkspace]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [reauth,setReauth]=useState(false);
  const active=useRef<AbortController|null>(null);
  useEffect(()=>()=>active.current?.abort(),[]);
  function reset(){
    active.current?.abort();active.current=null;setCode("");setInspection(null);
    setWorkspace("");setPhase("code");setBusy(false);setError("");setReauth(false);
  }
  async function inspect(event:FormEvent<HTMLFormElement>){
    event.preventDefault();
    if(!signedIn||active.current)return;
    const user_code=code.trim().toUpperCase();
    if(!validCliCode(user_code)){setError("Enter the eight-character code displayed in your terminal.");return;}
    const controller=new AbortController();active.current=controller;setBusy(true);setError("");setReauth(false);
    try{
      const response=await fetch("/api/cli/device/inspect",{method:"POST",credentials:"same-origin",cache:"no-store",signal:controller.signal,headers:{"Content-Type":"application/json"},body:JSON.stringify({user_code})});
      if(controller.signal.aborted)return;
      if(!response.ok){setReauth(response.status===401||response.status===403);setError(failure(response.status));setCode("");return;}
      const next=parseCliInspection(await response.json(),user_code);
      if(controller.signal.aborted)return;
      if(!next){setError(failure(503));setCode("");return;}
      setInspection(next);setWorkspace("");setCode("");setPhase("confirm");
    }catch{if(!controller.signal.aborted){setCode("");setError(failure(503));}}
    finally{if(active.current===controller){active.current=null;setBusy(false);}}
  }
  async function decide(decision:"approve"|"deny"){
    if(active.current||!inspection)return;
    if(Date.parse(inspection.expires_at)<=Date.now()){reset();setError("This code has expired. Request a new code in your terminal.");return;}
    if(decision==="approve"&&!inspection.workspaces.some(item=>item.id===workspace))return;
    const payload:CliDecision=decision==="approve"?{user_code:inspection.user_code,decision,workspace_id:workspace}:{user_code:inspection.user_code,decision};
    const controller=new AbortController();active.current=controller;setBusy(true);setError("");setReauth(false);
    try{
      const response=await fetch("/api/cli/device/decide",{method:"POST",credentials:"same-origin",cache:"no-store",signal:controller.signal,headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
      if(controller.signal.aborted)return;
      setInspection(null);setWorkspace("");
      if(response.status===204){setPhase(decision==="approve"?"approved":"denied");return;}
      setError(failure(response.status));setReauth(response.status===401||response.status===403);
      // Never retry an uncertain approval or retain reusable challenge data.
      setPhase(response.status>=500?"uncertain":"code");
    }catch{if(!controller.signal.aborted){setInspection(null);setWorkspace("");setError(failure(503));setPhase("uncertain");}}
    finally{if(active.current===controller){active.current=null;setBusy(false);}}
  }
  return <div className="hs-auth-shell"><header className="hs-auth-topbar"><Link href="/" className="hs-auth-brand">
    {/* eslint-disable-next-line @next/next/no-img-element */}<img src="/mark.svg" alt="" width={30} height={30}/><span>Hookstride<span className="text-[#ff8b65]">.</span></span></Link></header>
    <main className="hs-auth-grid"><section><div className="hs-auth-kicker">Secure CLI access</div><h1 className="hs-auth-title">Authorize your terminal.</h1>
      <p className="hs-auth-copy">Connect the Hookstride CLI to one workspace using the code shown in your own terminal. Only approve a request you started.</p></section>
      <section className="hs-auth-panel" aria-label="CLI authorization">
        {!signedIn?<><h2>Sign in to continue</h2><p className="hs-auth-sub">Sign in with your authenticator, then enter the terminal code here. The code is never passed through the sign-in URL.</p><Link className="hs-auth-submit" href={signin}>Sign in</Link></>:
          phase==="code"?<><h2>Enter your device code</h2><p className="hs-auth-sub">Use the code shown by your own Hookstride CLI. Do not enter a code someone else sent you.</p>
            <form className="hs-auth-form" onSubmit={inspect}><label htmlFor="cli-code" className="hs-auth-label">Device code</label><input id="cli-code" className="hs-auth-input" value={code} onChange={event=>setCode(event.target.value.toUpperCase())} maxLength={9} autoComplete="off" autoCapitalize="characters" spellCheck={false} placeholder="XXXX-XXXX" disabled={busy} required/>
              <button className="hs-auth-submit" disabled={busy}>{busy?"Checking…":"Continue"}</button></form></>:
          phase==="confirm"&&inspection?<><h2>Approve CLI access?</h2><p className="hs-auth-sub">Approving as {inspection.actor.email}. Code expires <DashboardDate value={inspection.expires_at}/>.</p>
            <label htmlFor="cli-workspace" className="hs-auth-label">Choose a workspace</label><select className="hs-auth-input" id="cli-workspace" value={workspace} onChange={event=>setWorkspace(event.target.value)} disabled={busy}><option value="">Select workspace</option>{inspection.workspaces.map(item=><option key={item.id} value={item.id}>{item.name} ({item.role})</option>)}</select>
            <p className="hs-auth-sub">The CLI may manage projects and interact with webhook resources in this workspace, within your role. It cannot manage account security, issue other credentials, change team membership or payments, or use operator access.</p>
            {!inspection.workspaces.length&&<p className="hs-auth-sub">No eligible workspace is available. Deny the request and check your role.</p>}
            <div className="hs-auth-form"><button type="button" className="hs-auth-submit" disabled={busy||!workspace} onClick={()=>void decide("approve")}>{busy?"Submitting…":"Approve CLI access"}</button>
              <button type="button" className="hs-auth-oauth" disabled={busy} onClick={()=>void decide("deny")}>Deny request</button></div></>:
          <><h2>{phase==="approved"?"CLI access approved":phase==="denied"?"Request denied":"Authorization not confirmed"}</h2><p role="status" className="hs-auth-sub">{phase==="approved"?"Return to your terminal to finish signing in. No credential is displayed in the browser.":phase==="denied"?"Return to your terminal. No credential was issued.":"Check your terminal before creating another request."}</p><Link href="/dashboard" className="hs-auth-oauth">Back to dashboard</Link></>}
        {error&&<p role="alert" className="hs-auth-sub">{error} {reauth&&<Link href={signin} className="underline">Sign in again</Link>}</p>}
        {phase==="code"&&error&&!reauth&&<button className="hs-auth-oauth" type="button" onClick={reset}>Clear code</button>}
      </section></main></div>;
}
