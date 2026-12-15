import { Check } from "lucide-react";
import { StatusPill } from "./primitives";
import { PLAN_TIERS } from "./fixtures";

export function SandboxBilling({ currentPlanId, setCurrentPlanId, billingRecords, triggerToast }) {
  return (
            <div className="space-y-6">
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                {PLAN_TIERS.map((plan) => {
                  const isCurrent = plan.id === currentPlanId;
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
                              Current Plan
                            </span>
                          )}
                        </div>
                        <div className="flex items-baseline gap-1">
                          <span className="text-2xl font-bold font-mono text-zinc-100">{plan.price}</span>
                          <span className="text-xs text-zinc-500">{plan.period}</span>
                        </div>
                        <p className="text-xs font-mono text-emerald-400">{plan.allowanceLabel}</p>
                        <ul className="space-y-1.5 pt-2 text-xs text-zinc-400">
                          {plan.features.map((f) => (
                            <li key={f} className="flex items-start gap-2">
                              <Check className="w-3.5 h-3.5 text-indigo-400 shrink-0 mt-0.5" />
                              <span>{f}</span>
                            </li>
                          ))}
                        </ul>
                      </div>

                      <button
                        onClick={() => {
                          setCurrentPlanId(plan.id);
                          triggerToast(
                            'Plan Updated',
                            `Switched workspace subscription to ${plan.name} (${plan.allowanceLabel}).`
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
                    </div>
                  );
                })}
              </div>

              <div className="rounded-xl bg-[#111113] border border-zinc-800/90 overflow-hidden">
                <div className="p-4 border-b border-zinc-800/90 flex items-center justify-between">
                  <div>
                    <h3 className="text-sm font-semibold text-zinc-100">Prepaid & Subscription Payment History</h3>
                    <p className="text-xs text-zinc-400 mt-0.5">
                      Prepaid and fixed-period billing with zero postpaid overage fees
                    </p>
                  </div>
                </div>
                <table className="w-full text-left border-collapse">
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
                    {billingRecords.map((rec) => (
                      <tr key={rec.id}>
                        <td className="py-3 px-4 font-mono text-zinc-400">{rec.date}</td>
                        <td className="py-3 px-4 text-zinc-200">{rec.description}</td>
                        <td className="py-3 px-4 font-mono text-[11px] text-zinc-500">{rec.reference}</td>
                        <td className="py-3 px-4 font-mono text-zinc-100">{rec.amount}</td>
                        <td className="py-3 px-4 text-right">
                          <StatusPill status={rec.status} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          );
}
