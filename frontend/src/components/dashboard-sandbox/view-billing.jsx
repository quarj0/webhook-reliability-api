import { useId, useState } from "react";
import { DashboardBillingHistory } from "../dashboard-billing-history";
import { DashboardFlexCreditPanel, DashboardPlanCards } from "../dashboard-plan-cards";
import { DashboardBillingTabs } from "../dashboard-billing-tabs";
import { CreditCard } from "lucide-react";
import { StatusPill } from "./primitives";
import { PLAN_TIERS, FLEX_PRESET_AMOUNTS } from "./fixtures";

export function SandboxBilling({
  currentPlanId, setCurrentPlanId, billingRecords, triggerToast, handlePurchaseFlexCredits,
  flexCreditsChoice, setFlexCreditsChoice, flexComputedPrice, flexPurchasedBalance,
}) {
  const [tab, setTab] = useState("overview");
  const amountId = useId();
  const amountHelpId = useId();
  const activePlan = PLAN_TIERS.find(plan => plan.id === currentPlanId) ?? PLAN_TIERS[0];
  const enteredAmount = Number(flexCreditsChoice);
  const creditAmount = Math.min(250000, Math.max(5000, Math.round(enteredAmount || 25000)));
  const formattedCredits = creditAmount.toLocaleString();
  const validCreditAmount = Number.isInteger(enteredAmount) && enteredAmount >= 5000 && enteredAmount <= 250000;
  function purchase(event) {
    event.preventDefault();
    if (validCreditAmount) handlePurchaseFlexCredits(event);
  }
  return (
            <div className="workspace-panels">
              <p className="rounded-xl border border-amber-500/25 bg-amber-500/10 p-3 text-xs text-amber-200">Billing preview with mock data. No payment is made in Test Mode, and automatic replay does not use another event credit.</p>
              <DashboardBillingTabs active={tab} onChange={setTab} />
              {tab === "overview" && (
                <>
                  <section className="workspace-card" aria-labelledby="current-plan-heading">
                    <div className="workspace-card-head"><h2 id="current-plan-heading">Current plan: {activePlan.name}</h2><span className="workspace-badge">Active</span></div>
                    <p>Current simulated subscription. No live plan or payment changes.</p>
                  </section>
                  <section className="workspace-card" aria-labelledby="workspace-allowance-heading">
                    <div className="workspace-card-head"><h2 id="workspace-allowance-heading">Workspace allowance</h2></div>
                    <p>{currentPlanId === "flex" ? `${flexPurchasedBalance.toLocaleString()} prepaid credits` : activePlan.allowanceLabel}</p>
                  </section>
                  <div className="workspace-actions"><button type="button" onClick={() => setTab("plans")} className="workspace-button">
                    {currentPlanId === "team" ? "Manage plan" : "Upgrade or buy credits"}
                  </button></div>
                </>
              )}
              {tab === "plans" && <section className="space-y-6" aria-label="Plans and credits">
              <DashboardPlanCards plans={PLAN_TIERS.map(plan => {
                const isCurrent = plan.id === currentPlanId;
                const isFlex = plan.id === "flex";
                return {
                  id: plan.id, name: plan.name,
                  badge: isCurrent ? "Current plan" : undefined,
                  price: isFlex ? `$${flexComputedPrice}` : plan.price,
                  period: isFlex ? "one-time prepaid" : plan.period,
                  allowance: isFlex ? `${formattedCredits} prepaid credits` : plan.allowanceLabel,
                  features: <ul className="plan-feature-list" aria-label={plan.name + " plan features"}>{plan.features.map(feature => <li key={feature}><span aria-hidden="true" className="plan-feature-mark">✓</span><span>{feature}</span></li>)}</ul>,
                  actions: isFlex ? <button type="button" className="workspace-button" onClick={purchase} disabled={!validCreditAmount}>
                    {isCurrent ? `Top Up +${formattedCredits} Credits ($${flexComputedPrice})` : `Buy ${formattedCredits} Flex Credits ($${flexComputedPrice})`}
                  </button> : <button type="button" className="workspace-button" disabled={isCurrent} onClick={() => {
                    setCurrentPlanId(plan.id);
                    triggerToast("Simulated plan updated", `Test Mode switched to ${plan.name} (${plan.allowanceLabel}). No live plan was changed.`);
                  }}>{isCurrent ? "Active Subscription" : `Switch to ${plan.name}`}</button>,
                };
              })} />
              <DashboardFlexCreditPanel>
              <form
                onSubmit={purchase}
                className="space-y-4 text-xs"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">

                      <h3 className="text-sm font-semibold text-zinc-100">
                        Purchase Prepaid Credits of Choice
                      </h3>
                    </div>
                    <p className="text-zinc-400 mt-1">
                      Select a preset pack or enter any custom credit volume ($2.99 per 25,000 prepaid credits).
                    </p>
                  </div>

                  {currentPlanId === 'flex' && (
                    <div className="px-3 py-2 rounded-lg bg-[#09090b] border border-zinc-800 text-right">
                      <span className="text-[10px] font-mono uppercase text-zinc-500 block">
                        Current Flex Balance
                      </span>
                      <span className="font-mono text-sm font-semibold text-emerald-400">
                        {flexPurchasedBalance.toLocaleString()} credits
                      </span>
                    </div>
                  )}
                </div>

                <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 items-end">
                  <div className="space-y-1.5">
                    <span className="text-zinc-400 block">Quick Credit Packs</span>
                    <div className="grid grid-cols-4 gap-1.5">
                      {FLEX_PRESET_AMOUNTS.map((amt) => {
                        const activePreset = Number(flexCreditsChoice) === amt;
                        return (
                          <button
                            key={amt}
                            type="button"
                            onClick={() => setFlexCreditsChoice(amt)}
                            className={`py-2 px-2 rounded-lg font-mono text-[11px] border cursor-pointer transition-colors ${
                              activePreset
                                ? 'bg-indigo-600/20 text-indigo-200 border-indigo-500/50'
                                : 'bg-[#09090b] text-zinc-400 border-zinc-800 hover:text-zinc-200'
                            }`}
                          >
                            {amt >= 1000 ? `${amt / 1000}k` : amt}
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    <label htmlFor={amountId} className="text-zinc-400 block">
                      Custom Credit Amount
                    </label>
                    <input
                      type="number" id={amountId} aria-describedby={amountHelpId}
                      min={5000} max={250000}
                      step={1}
                      required
                      value={flexCreditsChoice}
                      onChange={(e) => setFlexCreditsChoice(e.target.value)}
                      className="w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-100 focus:outline-none focus:border-indigo-500/60"
                    />
                    <p id={amountHelpId} className="text-zinc-400">Enter a whole amount from 5,000 to 250,000.</p>
                  </div>

                  <button
                    type="submit" disabled={!validCreditAmount}
                    className="w-full py-2.5 px-4 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium flex items-center justify-center gap-2 cursor-pointer disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    <CreditCard className="w-3.5 h-3.5" />
                    <span>
                      Purchase {formattedCredits} Credits • $
                      {flexComputedPrice}
                    </span>
                  </button>
                </div>
              </form>
              </DashboardFlexCreditPanel>
              </section>}
              {tab === "history" && <DashboardBillingHistory simulated
                description="These are simulated transactions. No payment was made."
                empty="No simulated payments yet."
                rows={billingRecords.map(rec => ({ ...rec, status: <StatusPill status={rec.status} /> }))}
              />}
            </div>
  );
}
