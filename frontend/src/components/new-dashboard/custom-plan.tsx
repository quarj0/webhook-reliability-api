"use client";

import { paystackDestination } from "@/lib/usd-checkout";
import { RETENTION_OPTIONS } from "@/lib/billing-catalog";
import { DashboardDate } from "../dashboard-date";
import { useEffect, useState } from "react";
import { formatMoney } from "@/lib/display-currency";
import type { BillingResponse } from "@/lib/console-entities";

const fields = [
  ["event_units", "Monthly event units", 1000000, 10000000, 100000],
  ["workspace_projects", "Projects", 10, 50, 1],
  ["retention_days", "Retention (days)", 90, 360, 30],
  ["delivery_capacity_per_second", "Deliveries per second", 50, 200, 25],
] as const;
const button = "rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium px-4 py-2 disabled:opacity-50";
const itemLabels = {
  base: "Base price", additional_event_units: "Additional event units",
  additional_projects: "Additional projects", additional_retention: "Extended history",
  additional_delivery_capacity: "Additional throughput",
};
type Item = {code:keyof typeof itemLabels; amount_cents:number};
type Estimate = {line_items?:Item[];amount_cents:number; quote:string; expires_at_epoch_seconds:number};

async function request(path:string, body?:object) {
  const response = await fetch(path, {cache:"no-store", ...(body ? {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body),
  } : {})});
  if (!response.ok) throw new Error();
  return response.json();
}

function WorkspaceTerms({base,retention}:{base:string;retention?:number}) {
  const [terms,setTerms] = useState<{active:number;limit:number|null;until:string|null;security:string[]}>();
  const [error,setError] = useState(false);
  const [attempt,retry] = useState(0);
  useEffect(()=>{
    const controller = new AbortController();
    void fetch(base+"commercial-entitlements",{cache:"no-store",signal:AbortSignal.any([controller.signal,AbortSignal.timeout(6000)])})
      .then(async response=>{
        if (!response.ok) throw new Error();
        const {workspace_projects:projects,enterprise_contract:contract,security_entitlements:security} = await response.json();
        if (!Number.isSafeInteger(projects.active) || projects.active<0 ||
            !(projects.limit===null || (Number.isSafeInteger(projects.limit) && projects.limit>=0)) ||
            typeof contract.approved!=="boolean" || (contract.approved && !Number.isFinite(Date.parse(contract.valid_until)))) throw new Error();
        if (!controller.signal.aborted) setTerms({
          active:projects.active,limit:projects.limit,until:contract.approved?contract.valid_until:null,
          security:[security?.mtls?.included===true?"mTLS":"",security?.saml_sso?.included===true?"SAML SSO":""].filter(Boolean),
        });
      }).catch(()=>{if (!controller.signal.aborted) setError(true);});
    return ()=>controller.abort();
  },[base,attempt]);
  if (error) return <p role="status">Current workspace terms unavailable. <button type="button" className="text-indigo-300 underline" onClick={()=>{setError(false);retry(n=>n+1);}}>Retry</button></p>;
  if (!terms) return <div role="status" aria-label="Loading workspace terms" className="h-9 rounded-lg bg-zinc-800/50 motion-safe:animate-pulse"/>;
  return <div className="flex flex-wrap gap-x-4 gap-y-2 rounded-lg border border-zinc-800 bg-[#09090b] p-3 text-zinc-300">
    <strong>Current workspace</strong>
    <span>{terms.active}{terms.limit===null?"":" / "+terms.limit} projects</span>
    {retention && <span>{retention}-day history</span>}
    {terms.security.map(name=><span key={name}>{name} included</span>)}
    {terms.until && <span>Agreement ends <DashboardDate value={terms.until}/></span>}
  </div>;
}

export function CustomPlan({project,plan,retention}:{project:string;retention?:number;plan:BillingResponse["commercial_plan"]}) {
  const base = "/api/control/projects/"+project+"/billing/";
  const [open,setOpen] = useState(false);
  const [selection,setSelection] = useState<Record<string,number>>(
    () => Object.fromEntries(fields.map(([key,,min])=>[key,min])));
  const [estimate,setEstimate] = useState<Estimate>();
  const [busy,setBusy] = useState(false);
  const [message,setMessage] = useState("");
  const [submitted,setSubmitted] = useState(false);
  const active = plan === "custom";
  async function review() {
    setBusy(true);
    setMessage("");
    try {
      const data = await request(base+"pricing-preview",{plan:"custom",...selection});
      if (data.plan !== "custom" || data.currency !== "USD" || data.payment_available !== false ||
          !data.commercial_review_required || !Number.isSafeInteger(data.amount_cents) ||
          data.amount_cents <= 0 || !data.quote || fields.some(([key])=>data[key]!==selection[key])) throw new Error();
      if (data.line_items!==undefined && (!Array.isArray(data.line_items) ||
          !data.line_items.every((item:Item)=>Object.hasOwn(itemLabels,item.code) && Number.isSafeInteger(item.amount_cents) && item.amount_cents>=0) ||
          data.line_items.reduce((sum:number,item:Item)=>sum+item.amount_cents,0)!==data.amount_cents)) throw new Error();
      setEstimate(data);
    } catch { setMessage("Could not confirm the estimate. Check the selected capacity and try again."); }
    finally { setBusy(false); }
  }
  async function submit() {
    if (!estimate) return;
    setBusy(true);
    setMessage("");
    let verified = false;
    try {
      const data = await request(base+"pricing-preview/verify",{quote:estimate.quote});
      if (data.plan!=="custom" || data.currency!=="USD" || data.amount_cents!==estimate.amount_cents ||
          fields.some(([key])=>data[key]!==selection[key])) throw new Error();
      verified = true;
      const ticket = await request("/api/support/tickets",{
        category:"billing",project_id:project,subject:"Custom plan review",
        description:["Please review this Custom monthly estimate: "+formatMoney("USD",data.amount_cents/100),
          ...fields.map(([key,label])=>label+": "+selection[key])].join("\n"),
      });
      if (!ticket.reference) throw new Error();
      setMessage("Review requested · "+ticket.reference);
      setSubmitted(true);
    } catch {
      if (!verified) setEstimate(undefined);
      setMessage(verified ? "Request unconfirmed. Check Support before resubmitting." : "Refresh your estimate before requesting review.");
    } finally { setBusy(false); }
  }
  async function download() {
    setBusy(true);
    try {
      const data = await request(base+"audit-export");
      if (!Array.isArray(data.events)) throw new Error();
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}));
      link.download = "workspace-audit.json";
      link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),1000);
      setMessage(data.truncated?"Exported the latest 1,000 audit entries.":"Audit export downloaded.");
    } catch { setMessage("Could not download workspace audit history."); }
    finally { setBusy(false); }
  }
  return <section aria-label="Custom plan" className="rounded-xl bg-[#111113] border border-zinc-800/90 p-5 space-y-4 text-xs">
    <div className="flex items-center justify-between gap-3 flex-wrap">
      <div><h2 className="text-sm font-semibold text-zinc-100">Custom {active && <span className="text-indigo-300">· Current plan</span>}</h2>
        <p className="mt-1 text-zinc-400">Team features with negotiated event volume, projects, retention and throughput.</p></div>
      <div className="flex flex-wrap gap-3">
        {(active || plan==="team") && <button type="button" disabled={busy} className="text-indigo-300" onClick={download}>Export audit log</button>}
        <button type="button" aria-expanded={open} className={button} onClick={()=>setOpen(!open)}>{open?"Close":active?"Review capacity":"Configure Custom"}</button>
      </div>
    </div>
    <VolumeReview project={project} />
    {open && !active && <ApprovedOffers base={base} project={project}/>}
    {open && <form onSubmit={e=>{e.preventDefault();if(!busy && !estimate) void review();}} className="space-y-4">
      <WorkspaceTerms base={base} retention={retention}/>
      <fieldset disabled={busy} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {fields.map(([key,label,min,max,step])=><label key={key} className="text-zinc-400">{label}
          {key==="retention_days" ? <select value={selection[key]} className="mt-1 w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-zinc-100"
            onChange={e=>{setSelection({...selection,[key]:Number(e.target.value)});setEstimate(undefined);setMessage("");setSubmitted(false);}}>
            {RETENTION_OPTIONS.map(days=><option key={days} value={days}>{days} days</option>)}
          </select> : <input required type="number" min={min} max={max} step={step} defaultValue={selection[key]}
            onChange={e=>{setSelection({...selection,[key]:e.target.valueAsNumber});setEstimate(undefined);setMessage("");setSubmitted(false);}}
            className="mt-1 w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-zinc-100"/>}
        </label>)}
      </fieldset>
      <p className="text-zinc-400">Custom starts at USD 100 for 30 days. Choose 7–90 days of history at the same base price. Higher delivery capacity requires commercial review.</p>
      {estimate?.line_items && <dl className="space-y-2 rounded-lg border border-zinc-800 bg-[#09090b] p-3">
        {estimate.line_items.filter(item=>item.amount_cents>0).map(item=><div key={item.code} className="flex justify-between gap-2">
          <dt className="text-zinc-400">{itemLabels[item.code]}</dt><dd className="font-mono">{formatMoney("USD",item.amount_cents/100)}</dd>
        </div>)}
      </dl>}
      {estimate ? <div className="flex flex-wrap items-center gap-4">
        <strong className="font-mono text-sm">{formatMoney("USD",estimate.amount_cents/100)} / month</strong>
        {!submitted && <button type="button" disabled={busy} className={button} onClick={submit}>Request Custom quote</button>}
      </div> : <button type="submit" disabled={busy} className={button}>Calculate estimate</button>}
    </form>}
    {open && estimate && selection.delivery_capacity_per_second===50 && !active &&
      <ApprovedOffers key={estimate.quote} base={base} project={project}
        selection={selection} cents={estimate.amount_cents}/>}
    {message && <p role="status" className="text-zinc-300">{message}</p>}
  </section>;
}

type Offer = {id:string;version:number;event_units:number;project_limit:number;retention_days:number;usd_cents:number;period_days:number};
const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
function validOffer(o:Offer) {
  return o?.version===1 && uuid.test(o.id) && o.period_days===30 &&
    [o.usd_cents,o.event_units,o.project_limit,o.retention_days].every(n=>Number.isSafeInteger(n)&&n>0);
}
function ApprovedOffers({base,project,selection,cents}:{base:string;project:string;selection?:Record<string,number>;cents?:number}) {
  const [offers,setOffers]=useState<Offer[]>([]);
  const [review,setReview]=useState<{offer:Offer;id:string;amount:number;expires:number}>();
  const [message,setMessage]=useState("");
  const [busy,setBusy]=useState(false);
  const [pending,setPending]=useState(false);
  useEffect(()=>{
    const controller=new AbortController();
    if(selection && cents){
      setOffers([{id:"configuration",version:1,period_days:30,event_units:selection.event_units,
        retention_days:selection.retention_days,project_limit:selection.workspace_projects,usd_cents:cents}]);
      return;
    }
    fetch(base+"usd-quote",{cache:"no-store",signal:controller.signal}).then(r=>r.ok?r.json():null)
      .then(data=>{if(Array.isArray(data?.custom_offers)) setOffers(data.custom_offers.filter(validOffer));})
      .catch(()=>{if(!controller.signal.aborted)setMessage("Could not load approved offers. Reopen Custom to retry.");});
    return ()=>controller.abort();
  },[base,selection,cents]);
  async function quote(offer:Offer) {
    setBusy(true);setMessage("");setReview(undefined);
    try {
      const q=await request(base+"usd-quote",{plan_code:"custom",...(selection?{configuration:selection}:{offer_id:offer.id})});
      const expires=Date.parse(q.expires_at);
      if(q.plan_code!=="custom" || q.currency!=="GHS" || q.list_currency!=="USD" ||
          q.list_amount_minor!==offer.usd_cents || q.monthly_event_quota!==offer.event_units ||
          !uuid.test(q.quote_id) || !Number.isSafeInteger(q.amount_minor) || q.amount_minor<100 ||
          !(expires>Date.now()) || !validOffer(q.custom_terms) || Object.entries(offer).some(([k,v])=>!(selection && k==="id") && q.custom_terms?.[k]!==v)) throw Error();
      setReview({offer,id:q.quote_id,amount:q.amount_minor,expires});
    } catch {setMessage("Custom checkout requires a workspace without an active paid plan or pending payment. If eligible, refresh your estimate and retry.");}
    finally {setBusy(false);}
  }
  async function confirm() {
    if(!review || pending || busy) return;
    if(Date.now()>=review.expires){setReview(undefined);setMessage("Quote expired. Review a fresh price.");return;}
    setPending(true);
    try {
      const url=paystackDestination(await request(base+"usd-checkout",{quote_id:review.id}));
      if(!url) throw Error();
      sessionStorage.setItem("hookstride:billing:checkout:"+project,"1");
      window.location.assign(url);
    } catch {setMessage("Checkout unconfirmed. Check payment history before trying again.");}
  }
  return <>
    {offers.map(o=><section key={o.id} className="space-y-2 rounded-lg border border-indigo-500/50 bg-[#09090b] p-4">
      <strong>{selection?"Custom checkout":"Approved Custom offer"} · {formatMoney("USD",o.usd_cents/100)} for 30 days</strong>
      <p>{o.event_units.toLocaleString()} events · {o.project_limit} projects · {o.retention_days} days of history</p>
      {review?.offer.id===o.id ? <>
        <p>One payment of {formatMoney("GHS",review.amount/100)}. No automatic renewal.</p>
        <p className="text-zinc-400">By continuing, you agree to the <a className="underline" href="/billing-policy">Billing and Refund Policy</a> and <a className="underline" href="/terms">Terms of Service</a>.</p>
        <button type="button" className={button} disabled={pending||busy} onClick={confirm}>Confirm Custom checkout</button>
        <button type="button" className="ml-4 text-zinc-300" disabled={pending} onClick={()=>setReview(undefined)}>Cancel</button>
      </> : <button type="button" className={button} disabled={busy||pending} onClick={()=>quote(o)}>Review Custom price</button>}
    </section>)}
    {message && <p role="status">{message}</p>}
  </>;
}

const workloadFields = [
  ["credits", "Monthly credits", 10_000_001, 1_000_000_000_000],
  ["peak", "Peak deliveries per second", 1, 1_000_000_000],
  ["size", "Typical payload (KiB)", 1, 256],
  ["fanout", "Destinations per event", 1, 250],
  ["history", "History (days)", 7, 360],
] as const;

function VolumeReview({ project }: { project: string }) {
  const [state, setState] = useState<"ready" | "sending" | "sent" | "unknown">("ready");
  const [reference, setReference] = useState("");
  async function submit(form: HTMLFormElement) {
    if (state !== "ready") return;
    const data = new FormData(form);
    const lines = [];
    for (const [key, label, min, max] of workloadFields) {
      const value = Number(data.get(key));
      if (!Number.isSafeInteger(value) || value < min || value > max) return;
      lines.push(label + ": " + value);
    }
    setState("sending");
    try {
      const ticket = await request("/api/support/tickets", {
        category: "billing", project_id: project, subject: "High-volume capacity review",
        description: ["Please assess this workload for a negotiated plan.", ...lines].join("\n"),
      });
      if (typeof ticket?.reference !== "string" || !ticket.reference.trim()) throw new Error();
      setReference(ticket.reference);
      setState("sent");
    } catch {
      setState("unknown");
    }
  }
  return (
    <details className="rounded-lg border border-zinc-800 p-3">
      <summary className="cursor-pointer font-medium text-indigo-300">
        More than 10 million credits a month?
      </summary>
      <p className="mt-2 text-zinc-400">
        Send your expected usage to Billing for a capacity and pricing review.
        This request won’t change your plan or start a payment.
      </p>
      <form className="mt-3 space-y-3" onSubmit={event => {
        event.preventDefault();
        void submit(event.currentTarget);
      }}>
        <fieldset disabled={state !== "ready"} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {workloadFields.map(([key, label, min, max]) => (
            <label key={key} className="min-w-0 text-zinc-300">{label}
              <input name={key} required type="number" step={1} min={min} max={max}
                className="mt-1 block w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-zinc-100" />
            </label>
          ))}
        </fieldset>
        {state === "sent" ? <p role="status">Billing review requested · {reference}</p>
          : state === "unknown" ? <p role="alert">Request unconfirmed. Check Support before resubmitting.</p>
          : <button className={button} disabled={state === "sending"} type="submit">
              {state === "sending" ? "Sending…" : "Request volume review"}
            </button>}
      </form>
    </details>
  );
}
