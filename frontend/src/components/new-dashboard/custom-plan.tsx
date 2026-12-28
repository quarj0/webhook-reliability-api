"use client";

import { useState } from "react";
import { formatMoney } from "@/lib/display-currency";
import type { BillingResponse } from "@/lib/console-entities";

const fields = [
  ["event_units", "Monthly event units", 1000000, 10000000, 100000],
  ["workspace_projects", "Projects", 10, 50, 1],
  ["retention_days", "Retention (days)", 90, 360, 30],
  ["delivery_capacity_per_second", "Deliveries per second", 50, 200, 25],
] as const;
const button = "rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium px-4 py-2 disabled:opacity-50";
type Estimate = {amount_cents:number; quote:string; expires_at_epoch_seconds:number};

async function request(path:string, body?:object) {
  const response = await fetch(path, {cache:"no-store", ...(body ? {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body),
  } : {})});
  if (!response.ok) throw new Error();
  return response.json();
}

export function CustomPlan({project,plan}:{project:string;plan:BillingResponse["commercial_plan"]}) {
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
    {open && <form onSubmit={e=>{e.preventDefault();void review();}} className="space-y-4">
      <fieldset disabled={busy} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {fields.map(([key,label,min,max,step])=><label key={key} className="text-zinc-400">{label}
          <input required type="number" min={min} max={max} step={step} defaultValue={selection[key]}
            onChange={e=>{setSelection({...selection,[key]:e.target.valueAsNumber});setEstimate(undefined);setMessage("");setSubmitted(false);}}
            className="mt-1 w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-zinc-100"/>
        </label>)}
      </fieldset>
      <p className="text-zinc-400">Estimates require commercial review. Requesting a quote sends these settings to Support without charging you or changing your plan.</p>
      {estimate ? <div className="flex flex-wrap items-center gap-4">
        <strong className="font-mono text-sm">{formatMoney("USD",estimate.amount_cents/100)} / month</strong>
        {!submitted && <button type="button" disabled={busy} className={button} onClick={submit}>Request Custom quote</button>}
      </div> : <button type="submit" disabled={busy} className={button}>Calculate estimate</button>}
    </form>}
    {message && <p role="status" className="text-zinc-300">{message}</p>}
  </section>;
}
