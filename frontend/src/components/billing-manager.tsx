"use client";

import { useState } from "react";
import type { BillingResponse } from "@/lib/console-entities";

export function BillingManager({ projectId, initial, reference }: {
  projectId: string; initial: BillingResponse; reference?: string;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState("");
  const base = "/api/control/projects/" + projectId + "/billing";
  async function act(endpoint: string, data: Record<string, string>) {
    const response = await fetch(base + endpoint, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    const parsed = await response.json() as { detail?: string; status?: string; authorization_url?: string };
    if (!response.ok) throw new Error(parsed.detail || "Billing operation failed.");
    return parsed;
  }
  async function checkout(plan: string) {
    if (!window.confirm("Proceed to secure Paystack checkout for this project?")) return;
    setBusy(true); setError("");
    try {
      const result = await act("/checkout", { plan_code: plan });
      if (!result.authorization_url) throw new Error("Checkout URL unavailable.");
      const url = new URL(result.authorization_url);
      if (url.protocol !== "https:" || !(url.hostname === "paystack.com" || url.hostname.endsWith(".paystack.com"))) {
        throw new Error("Unexpected payment destination.");
      }
      window.location.assign(url.toString());
    } catch (e) { setError((e as Error).message); setBusy(false); }
  }
  async function verify(ref: string) {
    setBusy(true); setError(""); setResult("");
    try {
      const response = await act("/verify", { reference: ref });
      setResult("Provider verification: " + (response.status || "unknown") + ". Refresh to see the latest subscription.");
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  return <div className="space-y-9">
    {error && <p role="alert" className="error">{error}</p>}
    {result && <p role="status" className="success">{result}</p>}
    {reference && <div className="panel p-6"><h2 className="mb-3 text-xl font-bold">Returned from Paystack</h2>
      <p className="muted mb-4 text-sm">We must verify the payment on the server before changing your subscription.</p>
      <button className="btn" disabled={busy} onClick={()=>void verify(reference)}>Verify payment</button>
    </div>}
    <div className="panel p-6"><h2 className="text-xl font-semibold">Current subscription</h2>
      <p className="mt-3 text-lg">Plan: <strong>{initial.subscription.plan_code}</strong> · {initial.subscription.status}</p>
      <p className="muted mt-2 text-sm">Billing provider: {initial.subscription.provider} · Flex credits: {initial.subscription.flex_credits}</p>
      {initial.subscription.current_period_end && <p className="muted mt-2 text-sm">Paid through {new Date(initial.subscription.current_period_end).toLocaleDateString("en-GB")}</p>}
    </div>
    <section><h2 className="mb-4 text-2xl font-bold">Plans</h2><div className="grid-cards">
      {Object.entries(initial.plans).map(([code,plan])=><div key={code} className="panel p-6">
        <h3 className="text-xl font-bold capitalize">{code}</h3>
        <p className="stat my-4">{plan.currency} {plan.amount_major.toFixed(2)}</p>
        <p className="muted min-h-16 text-sm">{plan.description}</p>
        <p className="muted mt-3 text-sm">{plan.billing_kind === "credits" ? plan.credits_per_purchase.toLocaleString()+" prepaid credits" : plan.monthly_event_quota?.toLocaleString()+" events/month"}</p>
        <button disabled={busy} className="btn mt-6 w-full" onClick={()=>void checkout(code)}>Continue to Paystack</button>
      </div>)}
    </div></section>
    <section><h2 className="mb-4 text-xl font-bold">Payment history (this project only)</h2>
      <div className="panel overflow-x-auto"><table className="table"><thead><tr><th>Reference</th><th>Plan</th><th>Amount</th><th>Status</th></tr></thead>
        <tbody>{initial.records.map(item=><tr key={item.reference}>
          <td className="text-sm">{item.reference}</td><td>{item.plan_code}</td>
          <td>{item.currency} {(item.amount_minor / 100).toFixed(2)}</td><td>{item.status}</td></tr>)}
          {initial.records.length===0&&<tr><td className="muted" colSpan={4}>No payments recorded for this project.</td></tr>}
        </tbody></table></div></section>
  </div>;
}
