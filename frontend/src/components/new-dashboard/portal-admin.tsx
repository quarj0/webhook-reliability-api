"use client";

import {useEffect, useState} from "react";
import {Layers} from "lucide-react";
import {DashboardDate} from "../dashboard-date";
import {liveRequest} from "./live-dashboard-api";

type Brand={name:string;accent:string;logo:string;hostname:string;proof?:string;verified:boolean};
type Destination={id:string;name:string;expires:string|null;routes:{id:string;event:string;enabled:boolean;source:string}[]};
type Settings={domain_access?:boolean;brand:Brand;plan:string;destinations:Destination[]};
type Link={token:string;expires:string;hostname?:string};
const card="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4 text-xs";
const field="block mt-1 w-full min-w-0 bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-zinc-100";
const primary="rounded-lg bg-indigo-600 hover:bg-indigo-500 px-3.5 py-2 text-white text-xs font-medium disabled:opacity-50";
const secondary="rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700 px-3.5 py-2 text-xs disabled:opacity-50";

const upgradeMessage="Customer Portal requires Flex or higher.";

export function PortalAdmin({project,onBilling}:{project:string;onBilling:()=>void}){
  const url="/api/control/projects/"+project+"/portal-sessions";
  const [settings,setSettings]=useState<Settings>();
  const [draft,setDraft]=useState<Brand>();
  const [selected,select]=useState("");
  const [routes,setRoutes]=useState<string[]>([]);
  const [notice,say]=useState("");
  const [busy,setBusy]=useState(false);
  const [link,setLink]=useState<Link>();
  const [requested,setRequested]=useState(false);
  const [version,reload]=useState(0);
  useEffect(()=>{
    if(!project)return;
    const controller=new AbortController();
    liveRequest(url,{signal:controller.signal}).then((data:Settings)=>{
      if(controller.signal.aborted)return;
      setSettings(data);setDraft(data.brand);select(data.destinations[0]?.id??"");
    }).catch((error)=>{
      if(controller.signal.aborted)return;
      if(error.status===403 && error.message===upgradeMessage)return say(upgradeMessage);
      say(error.status===403?"Only workspace owners and admins can manage customer access.":"Could not load the portal.");
    });
    return ()=>controller.abort();
  },[url,project,version]);
  const expiry=settings?.destinations.find(d=>d.id===selected)?.expires;
  useEffect(()=>{
    if(!expiry)return;
    const timer=setTimeout(()=>{setSettings(prev=>prev&&({...prev,destinations:prev.destinations.map(d=>d.id===selected?{...d,expires:null}:d)}));setLink(undefined);say("Link expired. Create a new link to continue.");},
      Math.max(0,Date.parse(expiry)-Date.now()));
    return ()=>clearTimeout(timer);
  },[expiry,selected]);
  if(notice===upgradeMessage || settings?.plan==="free")return (
    <section className={card}>
      <h3 className="text-sm font-semibold text-zinc-100">Customer Portal · Requires Flex+</h3>
      <p className="text-zinc-400">Upgrade to Flex or higher to share a branded webhook portal with your customers.</p>
      <button className={primary} onClick={onBilling}>View upgrade options</button>
    </section>
  );
  if(!settings||!draft)return <div className={card}>{notice?<p>{notice} <button className="underline" onClick={()=>{say("");reload(v=>v+1);}}>Retry</button></p>:<div className="h-12 bg-zinc-800 rounded motion-safe:animate-pulse" aria-label="Loading portal"/>}</div>;
  if(!["team","flex","custom"].includes(settings.plan))return <p role="alert">Portal access could not be verified.</p>;
  const domain=settings.domain_access===true || ["team","custom"].includes(settings.plan);
  const destination=settings.destinations.find(d=>d.id===selected);
  const brand=settings.brand;
  const active=Boolean(expiry);
  const origin=typeof location==="undefined"?"":location.origin;
  async function run(action:"save"|"verify"|"issue"|"revoke"){
    if(!draft||busy)return;
    if(action==="issue"&&active&&!confirm("Replace the existing link? It will stop working immediately."))return;
    if(action==="revoke"&&!confirm("Revoke this customer’s portal access?"))return;
    setBusy(true);say("");
    const {name,accent,logo,hostname}=draft;
    try{
      const result=await liveRequest(url,{method:action==="save"?"PUT":"POST",
        body:JSON.stringify(action==="save"?{name,accent,logo,hostname}:{action,destination:selected,routes})});
      if(action==="save"||action==="verify"){
        const saved=action==="save"?result:{...brand,verified:result.verified};
        setDraft(saved);setSettings(prev=>prev&&({...prev,brand:saved}));
        say(action==="save"?"Workspace branding saved.":"DNS ownership verified.");
      }else{
        setSettings(prev=>prev&&({...prev,destinations:prev.destinations.map(d=>d.id===selected?{...d,expires:result.expires??null}:d)}));
        setLink(action==="issue"?result:undefined);say(action==="issue"?"Customer link ready. Share it privately.":"Link revoked.");
      }
    }catch(error){say(error instanceof Error?error.message:"Could not confirm the update.");}
    finally{setBusy(false);}
  }
  async function copy(value:string){
    try{await navigator.clipboard.writeText(value);say("Copied to clipboard.");}
    catch{say("Clipboard unavailable. Select the link and copy it manually.");}
  }
  return <fieldset className="min-w-0 space-y-4" disabled={busy}>
    <section className={card}>
      <div className="flex flex-wrap items-center gap-2">
        <Layers size={16} className="text-indigo-400"/>
        <h2 className="font-semibold text-sm">Customer Portal Branding &amp; Domains</h2>
        <span className="rounded bg-indigo-500/15 px-2 py-1 text-indigo-300 capitalize">{settings.plan} · White-label</span>
      </div>
        <div className="grid sm:grid-cols-3 gap-4">
          <label>Portal Brand Name<input className={field} maxLength={64} value={draft.name} onChange={e=>setDraft({...draft,name:e.target.value})}/></label>
          <label>Accent Color<input type="color" className={field+" h-9"} value={draft.accent} onChange={e=>setDraft({...draft,accent:e.target.value})}/></label>
          <label>Logo · PNG up to 64 KB<input type="file" accept="image/png" className={field} onChange={e=>{
            const file=e.target.files?.[0];if(!file)return;
            if(file.type!=="image/png"||file.size>65536){say("Choose a PNG up to 64 KB.");return;}
            const reader=new FileReader();reader.onload=()=>setDraft(old=>old&&({...old,logo:String(reader.result)}));reader.readAsDataURL(file);
          }}/></label>
        </div>
        <div className="flex gap-3 items-center p-4 bg-[#09090b] rounded-lg border-l-4" style={{borderColor:draft.accent}}>
          {draft.logo&&<img src={draft.logo} className="max-w-24 h-8 object-contain" alt="Portal logo"/>}
          <span className="break-all font-semibold">{draft.name}</span>
          {draft.logo&&<button className="text-indigo-300" onClick={()=>setDraft({...draft,logo:""})}>Remove logo</button>}
        </div>
        {!domain && settings.plan==="flex" && <div className="text-zinc-400">
          Custom domain · USD 5/year
          <button className={secondary+" ml-3"} disabled={busy||requested} onClick={async()=>{
            setBusy(true);
            try {
              const result=await liveRequest("/api/support/tickets",{method:"POST",body:JSON.stringify({
                category:"billing",project_id:project,subject:"Flex portal domain invoice",
                description:"Please send an invoice for the annual USD 5 custom portal domain add-on.",
              })});
              if(!result.reference)throw new Error();
              setRequested(true);
              say("Invoice requested · "+result.reference);
            }catch{say("Invoice request unconfirmed. Check Support before trying again.");}
            finally{setBusy(false);}
          }}>{requested?"Invoice requested":"Request invoice"}</button>
        </div>}
        {domain&&<label className="block max-w-lg">Custom Domain · One per workspace<input className={field} value={draft.hostname} placeholder="webhooks.example.com" onChange={e=>setDraft({...draft,hostname:e.target.value})}/></label>}
        <button className={primary} disabled={!draft.name.trim()} onClick={()=>run("save")}>Save branding</button>
        {domain&&brand.hostname&&brand.hostname===draft.hostname&&<div className="space-y-2 break-all text-zinc-400">
          <p>Add a DNS TXT record for <code>_hookstride-portal.{brand.hostname}</code> with value <code>{brand.proof}</code>.</p>
          <button className={secondary} onClick={()=>run("verify")}>{brand.verified?"Renew verification":"Verify domain"}</button>
          {brand.verified&&<p>Ownership verified. Before sharing a custom link, serve /portal, /customer-webhooks.js and /api/customer-portal over HTTPS on this subdomain through your proxy. Forward only these paths without cookies.</p>}
        </div>}
    </section>
    {notice&&<p className="text-xs text-indigo-300" role="status">{notice}</p>}
    <section className={card}>
      <h2 className="font-semibold text-sm">Customer access</h2>
      {!destination?<p>Register an active HTTP receiver in Destinations first.</p>:<>
        <label className="block max-w-lg">Merchant destination<select className={field} value={selected} onChange={e=>{select(e.target.value);setRoutes([]);setLink(undefined);say("");}}>
          {settings.destinations.map(d=><option key={d.id} value={d.id}>{d.name}</option>)}
        </select></label>
        <p className="text-zinc-400">Choose which event subscriptions this customer can change. Only exact event connections are eligible. Each link allows one signed test using your event allowance.</p>
        {!destination.routes.length&&<p className="text-zinc-400">This link allows a signed test only. To offer subscriptions, add an exact event connection in Inbound Sources.</p>}
        <div className="grid sm:grid-cols-2 md:grid-cols-3 gap-2">
          {destination.routes.map(row=><label key={row.id} className="flex items-center gap-2 rounded-lg border border-zinc-800 bg-[#09090b] p-3">
            <input type="checkbox" checked={routes.includes(row.id)}
              disabled={!routes.includes(row.id)&&(routes.length>=100||destination.routes.some(other=>other.event===row.event&&routes.includes(other.id)))} onChange={e=>setRoutes(e.target.checked?[...routes,row.id]:routes.filter(id=>id!==row.id))}/>
            <span className="break-all">{row.source} · {row.event} ({row.enabled?"On":"Off"})</span>
          </label>)}
        </div>
        <div className="flex flex-wrap gap-2 items-center">
          <button className={primary} onClick={()=>run("issue")}>{active?"Replace link":"Create customer link"}</button>
          {active&&<button className={secondary} onClick={()=>run("revoke")}>Revoke link</button>}
          <span className="text-zinc-400">{active?<>Expires <DashboardDate value={destination.expires}/></>:"Valid for up to 15 minutes"}</span>
        </div>
        {link&&<>
          <input aria-label="Private portal link" className={field} readOnly value={origin+"/portal#"+link.token} onFocus={e=>e.target.select()}/>
          <div className="flex flex-wrap gap-2">
            <a className={secondary} href={origin+"/portal#"+link.token} target="_blank" rel="noopener noreferrer">Open portal</a>
            <button className={secondary} onClick={()=>copy(origin+"/portal#"+link.token)}>Copy link</button>
            {brand.verified&&link.hostname===brand.hostname&&<button className={secondary} onClick={()=>copy("https://"+brand.hostname+"/portal#"+link.token)}>Copy custom link</button>}
            <button className={secondary} onClick={()=>copy('<customer-webhooks session="'+link.token+'"></customer-webhooks>\n<script src="'+origin+'/customer-webhooks.js" defer></script>')}>Copy embed code</button>
          </div>
          <p className="text-zinc-400">Keep links and embed codes private. Embed only on the intended customer’s authenticated page.</p>
        </>}
      </>}
    </section>
  </fieldset>;
}
