"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";
import { Bell } from "lucide-react";
import { LogoutButton } from "@/components/logout-button";
import type { Project } from "@/lib/types";

type Props = {
  email?: string;
  workspaceName?: string;
  projects?: Project[];
  supportStaff?: boolean;
};
type NavItem = { label: string; icon: ReactNode; href: string; active?: boolean };

export function DashboardSidebar({
  email,
  workspaceName,
  projects = [],
  supportStaff = false,
}: Props) {
  const pathname = usePathname();
  const router = useRouter();
  const [expanded, setExpanded] = useState(false);
  const match = pathname.match(
    /^\/dashboard\/projects\/([a-f\d-]{36})(?:\/|$)/i,
  );
  const activeProject = match
    ? projects.find(
        (project) => project.id.toLowerCase() === match[1].toLowerCase(),
      )
    : projects.length === 1
      ? projects[0]
      : undefined;
  const projectBase = activeProject
    ? "/dashboard/projects/" + activeProject.id
    : "";
  const projectPath = match ? "/dashboard/projects/" + match[1] : "";
  const accountName =
    activeProject?.account_name || workspaceName || "Hookstride";
  const projectName = activeProject?.name || "Developer console";
  const role = activeProject?.role ?? "";

  // Django's production sidebar uses real project anchors and only exposes
  // privileged account actions to the corresponding membership role.
  const items: NavItem[] = [
    {
      label: "Overview",
      icon: "⌂",
      href: projectPath || "/dashboard",
      active:
        pathname === "/dashboard" ||
        Boolean(projectPath && pathname === projectPath),
    },
    ...(projectBase
      ? [
          {
            label: "Destinations",
            icon: "↗",
            href: projectBase + "/destinations",
          },
          { label: "API keys", icon: "⌘", href: projectBase + "#keys" },
          { label: "Connections", icon: "⇄", href: projectBase + "/incoming" },
          { label: "Delivery logs", icon: "◴", href: projectBase + "/events" },
          { label: "Analytics", icon: "▥", href: projectBase + "/analytics" },
        ]
      : []),
    ...(projectBase && ["owner", "admin"].includes(role)
      ? [{ label: "Team", icon: "♙", href: projectBase + "/team" }]
      : []),
    ...(projectBase && role === "owner"
      ? [
          { label: "Alerts", icon: <Bell size={13} aria-hidden="true" />, href: projectBase + "/alerts" },
          { label: "Billing", icon: "▦", href: projectBase + "/billing" },
        ]
      : []),
  ];
  // Account-level pages are not scoped to the open project, so they sit in
  // their own group instead of between project items.
  const accountItems: NavItem[] = [
    ...(supportStaff
      ? [{ label: "Support inbox", icon: "✉", href: "/dashboard/support" }]
      : []),
    {
      label: "Account settings",
      icon: "⚙",
      href: "/dashboard/account",
      active: pathname.startsWith("/dashboard/account"),
    },
    { label: "Authenticator", icon: "◇", href: "/dashboard/security" },
    { label: "Control token", icon: "◎", href: "/dashboard/control-token" },
  ];
  function selected(item: NavItem) {
    if (item.active) return true;
    const basePath = item.href.split("#")[0];
    return Boolean(
      projectPath &&
      basePath.startsWith(projectPath + "/") &&
      (pathname === basePath || pathname.startsWith(basePath + "/")),
    );
  }
  function renderItem(item: NavItem) {
    const path = item.href.split("#")[0];
    function prefetch() {
      if (path !== pathname) router.prefetch(path);
    }
    return (
      <Link
        key={item.label}
        href={item.href}
        className={selected(item) ? "current" : ""}
        aria-current={selected(item) ? "page" : undefined}
        onClick={() => setExpanded(false)}
        onMouseEnter={prefetch}
        onFocus={prefetch}
      >
        <span className="nav-symbol" aria-hidden="true">
          {item.icon}
        </span>
        <span>{item.label}</span>
      </Link>
    );
  }
  return (
    <aside className="console-sidebar">
      <Link
        className="console-brand"
        href="/dashboard"
        aria-label="Hookstride dashboard"
      >
        <span className="auth-mark">
          W<span>.</span>
        </span>
        <strong>
          HOOKSTRIDE <small>WORKSPACE</small>
        </strong>
      </Link>
      <button
        className="console-mobile-menu"
        data-hs-workspace-menu=""
        type="button"
        aria-controls="workspace-navigation"
        aria-expanded={expanded}
        aria-label="Toggle workspace navigation"
        onClick={() => setExpanded((value) => !value)}
      >
        <span aria-hidden="true">☰</span>{" "}
        <span className="mobile-menu-text">Menu</span>
      </button>
      <span className="side-label">WORKSPACE</span>
      <div className="sidebar-workspace">
        <span className="workspace-avatar">
          {accountName.slice(0, 1).toUpperCase()}
        </span>
        <span>
          {accountName}
          <small>{projectName}</small>
        </span>
      </div>
      <nav
        className={"console-nav" + (expanded ? " is-open" : "")}
        aria-label="Workspace navigation"
        id="workspace-navigation"
      >
        {items.map(renderItem)}
        <div role="group" aria-labelledby="nav-account-label">
          <span id="nav-account-label" className="nav-group-label">
            Account
          </span>
          {accountItems.map(renderItem)}
        </div>
      </nav>
      <div className="console-sidebar-bottom">
        <span className="account-email">{email || "Your account"}</span>
        <LogoutButton />
      </div>
    </aside>
  );
}
