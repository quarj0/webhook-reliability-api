import Link from "next/link";

export type DashboardRouteTab = { id: string; label: string; href?: string };

export function DashboardRouteTabs({ label, items, active, onChange }: {
  label: string; items: readonly DashboardRouteTab[]; active: string; onChange?: (id: string) => void;
}) {
  return <nav className="workspace-actions hs-route-tabs" aria-label={label}>
    {items.map(tab => tab.href
      ? <Link key={tab.id} href={tab.href} aria-current={active === tab.id ? "page" : undefined}>{tab.label}</Link>
      : <button type="button" key={tab.id} aria-pressed={active === tab.id} onClick={() => onChange?.(tab.id)}>{tab.label}</button>)}
  </nav>;
}

export const dashboardAccountTabs = [
  { id: "general", label: "General" },
  { id: "security", label: "Security" },
  { id: "tokens", label: "Control tokens" },
] as const;

export const dashboardProjectSettingsTabs = [
  { id: "general", label: "General" },
  { id: "access", label: "Access" },
  { id: "usage", label: "Usage" },
  { id: "keys", label: "API keys" },
  { id: "recovery", label: "Recovery" },
] as const;

export const dashboardWorkspaceTabs = [
  { id: "general", label: "General" },
  { id: "team", label: "Team" },
] as const;
