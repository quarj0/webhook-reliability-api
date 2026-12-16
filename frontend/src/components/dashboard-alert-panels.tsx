import type { ReactNode } from "react";

export const alertPanelClass = "rounded-xl border border-zinc-800/90 bg-[#111113] text-zinc-100";
export const alertChannelGridClass = "grid grid-cols-1 gap-4 md:grid-cols-3";
export const alertChannelCardClass = alertPanelClass + " min-w-0 space-y-2.5 p-4";
export const alertRowClass = "flex flex-wrap items-center justify-between gap-4 p-4 text-xs";

export function DashboardAlertPanel({ title, description, children, actions, busy }: {
  title: string;
  description?: string;
  children: ReactNode;
  actions?: ReactNode;
  busy?: boolean;
}) {
  return <section className={alertPanelClass + " overflow-hidden"} aria-label={title} aria-busy={busy}>
    <header className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-800/90 p-4">
      <div><h2 className="text-sm font-semibold text-zinc-100">{title}</h2>
        {description && <p className="mt-0.5 text-xs text-zinc-400">{description}</p>}
      </div>
      {actions}
    </header>
    {children}
  </section>;
}
