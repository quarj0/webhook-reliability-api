import { useId, useState } from "react";
import { DashboardBillingTabs } from "../dashboard-billing-tabs";
import { Check, CreditCard } from "lucide-react";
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
            <div className="space-y-6">
              <p className="rounded-xl border border-amber-500/25 bg-amber-500/10 p-3 text-xs text-amber-200">Billing preview with mock data. No payment is made in Test Mode, and automatic replay does not use another event credit.</p>
              <DashboardBillingTabs active={tab} onChange={setTab} />
              {tab === "overview" && (
                <section className="space-y-3 rounded-xl border border-zinc-800 bg-[#111113] p-5" aria-label="Current plan">
                  <h2 className="text-sm font-semibold text-zinc-100">Current plan: {activePlan.name}</h2>
                  <dl className="text-xs text-zinc-400">
                    <dt>Workspace allowance</dt>
                    <dd className="mt-1 font-mono text-zinc-100">
                      {currentPlanId === "flex" ? `${flexPurchasedBalance.toLocaleString()} prepaid credits` : activePlan.allowanceLabel}
                    </dd>
                  </dl>
                  <button type="button" onClick={() => setTab("plans")} className="rounded-lg bg-indigo-600 px-3 py-2 text-xs font-medium text-white hover:bg-indigo-500">
                    Manage simulated plan
                  </button>
                </section>
              )}
              {tab === "plans" && <section className="space-y-6" aria-label="Plans and credits">
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                {PLAN_TIERS.map((plan) => {
                  const isCurrent = plan.id === currentPlanId;
                  const isFlex = plan.id === 'flex';
                  return (
                    <div
                      key={plan.id}
                      className={`p-5 rounded-xl bg-[#111113] border flex flex-col justify-between space-y-4 ${
                        isCurrent ? 'border-indigo-500/60' : 'border-zinc-800/90'
                      }`}
                    >
                      <div className="space-y-2">
                        <div className="flex items-center justify-between">
                          <span className="text-sm font-semibold text-zinc-100">{plan.name}</span>
                          {isCurrent && (
                            <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 text-[10px] font-mono">
                              {isFlex
                                ? `Active • ${flexPurchasedBalance.toLocaleString()} cr`
                                : 'Current Plan'}
                            </span>
                          )}
                        </div>
                        <div className="flex items-baseline gap-1">
                          <span className="text-2xl font-bold font-mono text-zinc-100">
                            {isFlex ? `$${flexComputedPrice}` : plan.price}
                          </span>
                          <span className="text-xs text-zinc-500">
                            {isFlex
                              ? `for ${formattedCredits} credits`
                              : plan.period}
                          </span>
                        </div>
                        <p className="text-xs font-mono text-emerald-400">
                          {isFlex
                            ? `${formattedCredits} prepaid credits`
                            : plan.allowanceLabel}
                        </p>
                        <ul className="space-y-1.5 pt-2 text-xs text-zinc-400">
                          {plan.features.map((f) => (
                            <li key={f} className="flex items-start gap-2">
                              <Check className="w-3.5 h-3.5 text-indigo-400 shrink-0 mt-0.5" />
                              <span>{f}</span>
                            </li>
                          ))}
                        </ul>
                      </div>

                      {isFlex ? (
                        <button
                          type="button"
                          onClick={purchase}
                          disabled={!validCreditAmount}
                          className="w-full py-2 rounded-lg text-xs font-medium bg-indigo-600 hover:bg-indigo-500 text-white cursor-pointer disabled:cursor-not-allowed disabled:opacity-60"
                        >
                          {isCurrent
                            ? `Top Up +${formattedCredits} Credits ($${flexComputedPrice})`
                            : `Buy ${formattedCredits} Flex Credits ($${flexComputedPrice})`}
                        </button>
                      ) : (
                        <button
                          onClick={() => {
                            setCurrentPlanId(plan.id);
                            triggerToast(
                              'Simulated plan updated',
                              `Test Mode switched to ${plan.name} (${plan.allowanceLabel}). No live plan was changed.`
                            );
                          }}
                          disabled={isCurrent}
                          className={`w-full py-2 rounded-lg text-xs font-medium cursor-pointer ${
                            isCurrent
                              ? 'bg-zinc-900 text-zinc-500 border border-zinc-800 cursor-default'
                              : 'bg-indigo-600 hover:bg-indigo-500 text-white'
                          }`}
                        >
                          {isCurrent ? 'Active Subscription' : `Switch to ${plan.name}`}
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>

              {/* Flex Prepaid Credits of Choice Configurator */}
              <form
                onSubmit={purchase}
                className="p-5 rounded-xl bg-[#111113] border border-indigo-500/30 space-y-4 text-xs"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 font-mono text-[10px] uppercase">
                        Flex Credit Builder
                      </span>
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
              </section>}
              {tab === "history" && <section className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden" aria-label="Simulated payment history">
                <div className="p-4 border-b border-zinc-800/90 flex items-center justify-between">
                  <div>
                    <h3 className="text-sm font-semibold text-zinc-100">
                      Payment history
                    </h3>
                    <p className="text-xs text-zinc-400 mt-0.5">
                      These are simulated transactions. No payment was made.
                    </p>
                  </div>
                </div>
                <div className="overflow-x-auto"><table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-zinc-800/90 text-[11px] font-mono uppercase text-zinc-500 bg-[#0c0c0e]">
                      <th className="py-2.5 px-4">Date</th>
                      <th className="py-2.5 px-4">Description</th>
                      <th className="py-2.5 px-4">Reference</th>
                      <th className="py-2.5 px-4">Amount</th>
                      <th className="py-2.5 px-4 text-right">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-800/70 text-xs">
                    {!billingRecords.length && <tr><td className="p-4 text-zinc-400" colSpan={5}>No simulated payments yet.</td></tr>}
                    {billingRecords.map((rec) => (
                      <tr key={rec.id}>
                        <td className="py-3 px-4 font-mono text-zinc-400">{rec.date}</td>
                        <td className="py-3 px-4 text-zinc-200">{rec.description}</td>
                        <td className="py-3 px-4 font-mono text-[11px] text-zinc-500">
                          {rec.reference}
                        </td>
                        <td className="py-3 px-4 font-mono text-zinc-100">{rec.amount}</td>
                        <td className="py-3 px-4 text-right">
                          <StatusPill status={rec.status} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table></div>
              </section>}
            </div>
  );
}
