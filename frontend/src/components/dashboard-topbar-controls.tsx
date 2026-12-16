"use client";

import Link from "next/link";
import { Menu, Search, Send, UserCog } from "lucide-react";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

const DrawerContext = createContext<{ open: boolean; setOpen: (open: boolean) => void } | null>(null);

export function DashboardDrawerProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return <DrawerContext.Provider value={{ open, setOpen }}>{children}</DrawerContext.Provider>;
}

export function useDashboardDrawer() {
  const value = useContext(DrawerContext);
  if (!value) throw new Error("Dashboard navigation is outside its drawer provider.");
  return value;
}

export function DashboardMenuButton({ open, onOpen, mode, navigationId }: {
  open: boolean; onOpen: () => void; mode?: "live" | "test"; navigationId: string;
}) {
  return <button type="button" data-hs-dashboard-menu={mode ? undefined : ""} className={mode ? "hs-topbar-mode" : "hs-topbar-menu"}
    data-mode={mode} aria-expanded={open} aria-controls={navigationId}
    aria-label={mode ? `Open navigation (${mode === "live" ? "Production" : "Test"} mode)` : "Open navigation menu"} onClick={onOpen}>
    {mode ? <><i aria-hidden="true" />{mode === "live" ? "Prod" : "Test"}</> : <Menu size={16} aria-hidden="true" />}
  </button>;
}

export function LiveDashboardMenuButton({ mode }: { mode?: "live" }) {
  const { open, setOpen } = useDashboardDrawer();
  return <DashboardMenuButton mode={mode} open={open} navigationId="hs-dashboard-navigation" onOpen={() => setOpen(!open)} />;
}

type Action = { href: string; onClick?: never } | { href?: never; onClick: () => void } | { href?: never; onClick?: never };

function TopbarAction({ action, className, children, label, shortcut }: {
  action: Action; className: string; children: ReactNode; label: string; shortcut?: string;
}) {
  if (action.href) return <Link className={className} href={action.href} aria-label={label} aria-keyshortcuts={shortcut}>{children}</Link>;
  return <button type="button" className={className} onClick={action.onClick} aria-label={label}
    aria-keyshortcuts={shortcut} disabled={!action.onClick} title={action.onClick ? label : "Unavailable"}>{children}</button>;
}

export function DashboardTopbarActions({ search, test, account, accountName, mobileMode }: {
  search: Action; test: Action; account: Action; accountName: string; mobileMode: ReactNode;
}) {
  useEffect(() => {
    if (!search.href && !search.onClick) return;
    function shortcut(event: KeyboardEvent) {
      if (event.key !== "/" || event.ctrlKey || event.altKey || event.metaKey || event.shiftKey || event.defaultPrevented ||
          document.querySelector('[role="dialog"][aria-modal="true"]') ||
          (event.target instanceof Element && event.target.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"])'))) return;
      const trigger = document.querySelector<HTMLElement>(".hs-shared-topbar .hs-dashboard-log-search");
      if (!trigger || !trigger.getClientRects().length) return;
      event.preventDefault();
      trigger.click();
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, [search.href, search.onClick]);

  return <>
    {mobileMode}
    <TopbarAction action={search} className="hs-dashboard-log-search" label="Search event logs" shortcut="/">
      <Search size={14} aria-hidden="true" /><span>Search event logs...</span><kbd aria-hidden="true">/</kbd>
    </TopbarAction>
    <TopbarAction action={test} className="hs-dashboard-test-action" label="Send test event">
      <Send size={14} aria-hidden="true" /><span>Send Test Event</span>
    </TopbarAction>
    <TopbarAction action={account} className="hs-console-account" label="Account Settings">
      <UserCog size={14} aria-hidden="true" /><span>{accountName}</span>
    </TopbarAction>
  </>;
}
