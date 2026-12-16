import type { ReactNode } from "react";

type PlanCard = {
  id: string;
  name: string;
  badge?: string;
  price: ReactNode;
  period?: string;
  allowance: string;
  description?: string;
  features?: ReactNode;
  actions?: ReactNode;
};

export function DashboardPlanCards({ plans }: { plans: PlanCard[] }) {
  return <section className="workspace-card" aria-labelledby="compare-plan-heading">
    <div className="workspace-card-head">
      <div>
        <h2 id="compare-plan-heading">Compare plans</h2>
        <p>Compare included features, event allowances and resource limits.</p>
      </div>
    </div>
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-3" aria-label="Compare plan allowances">
      {plans.map(plan => <article key={plan.id} className={`flex min-w-0 flex-col justify-between gap-4 rounded-xl border bg-[var(--console-panel)] p-4 ${plan.badge ? "border-indigo-500/60" : "border-[var(--console-border)]"}`}>
        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-[var(--console-text)]">{plan.name}</h3>
            {plan.badge && <span className="workspace-badge">{plan.badge}</span>}
          </div>
          <div className="flex flex-wrap items-baseline gap-1">
            <span className="font-mono text-2xl font-semibold text-[var(--console-text)]">{plan.price}</span>
            {plan.period && <span className="workspace-muted text-xs">{plan.period}</span>}
          </div>
          <p><strong>{plan.allowance}</strong></p>
          {plan.description && <p>{plan.description}</p>}
          {plan.features}
        </div>
        {plan.actions && <div className="flex w-full flex-wrap gap-2">{plan.actions}</div>}
      </article>)}
    </div>
  </section>;
}

export function DashboardFlexCreditPanel({ children, unavailable = false }: { children: ReactNode; unavailable?: boolean }) {
  return <section className="workspace-card" aria-labelledby="flex-credit-builder-heading">
    <div className="workspace-card-head">
      <div>
        <h2 id="flex-credit-builder-heading">Flex Credit Builder</h2>
        <p>Choose the prepaid event credits to purchase.</p>
      </div>
      {unavailable && <span className="workspace-badge">Unavailable</span>}
    </div>
    {children}
  </section>;
}
