import Link from "next/link";
import type { ReactNode } from "react";

// This frame deliberately knows nothing about fixtures, sessions or APIs.
export function DashboardBrand() {
  return (
    <div className="flex min-w-0 items-center gap-2.5">
      <span aria-hidden="true" className="grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-indigo-600 font-mono text-xs font-bold text-white">HS</span>
      <span className="min-w-0">
        <span className="block text-sm leading-none font-semibold tracking-tight text-[var(--console-text)]">Hookstride</span>
        <span className="block truncate font-mono text-[10px] text-[var(--console-muted)]">Webhook Infrastructure</span>
      </span>
    </div>
  );
}

export function DashboardModeSwitch({ mode, href, onSwitch }: { mode: "live" | "test"; href?: string; onSwitch?: () => void }) {
  const common = "rounded-md px-2 py-1.5 text-center font-mono text-[11px] leading-tight";
  const inactive = common + " text-[var(--console-muted)] hover:text-[var(--console-text)]";
  return (
    <div className="space-y-1">
      <span className="block font-mono text-[10px] uppercase text-[var(--console-muted)]">Environment</span>
      <nav aria-label="Dashboard mode" className="grid grid-cols-2 gap-1 rounded-lg border border-[var(--console-border)] bg-[var(--console-canvas)] p-1">
        {mode === "live" ? (
          <span aria-current="page" className={common + " border border-emerald-500/30 bg-emerald-500/15 text-[var(--hs-success)]"}>Live dashboard</span>
        ) : (
          // Soft navigation without prefetch: only enter Live if the user switches.
          <Link href={href ?? "/dashboard"} prefetch={false} className={inactive} onClick={onSwitch}>Live dashboard</Link>
        )}
        {mode === "test" ? (
          <span aria-current="page" className={common + " border border-amber-500/30 bg-amber-500/15 text-[var(--hs-test-mode)]"}>Testing</span>
        ) : (
          <Link href={href ?? "/dashboard-test"} prefetch={false} className={inactive} onClick={onSwitch}>Open Test Mode</Link>
        )}
      </nav>
    </div>
  );
}

export function DashboardTopbar({ heading, actions, menu }: { heading: ReactNode; actions: ReactNode; menu?: ReactNode }) {
  return (
    <header className="console-topbar hs-shared-topbar">
      <div className="hs-console-context flex min-w-0 items-center gap-2.5">
        {menu}
        {heading}
      </div>
      <div className="topbar-links">{actions}</div>
    </header>
  );
}

export function DashboardMetrics({ children }: { children: ReactNode }) {
  return <dl className="hs-usage-grid hs-shared-metrics">{children}</dl>;
}

export function DashboardMonitoring({ children }: { children: ReactNode }) {
  return <div className="hs-overview-monitoring hs-shared-monitoring">{children}</div>;
}
