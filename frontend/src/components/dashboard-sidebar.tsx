"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState, type ReactNode } from "react";
import {
  Bell,
  ChartNoAxesColumn,
  CreditCard,
  Inbox,
  TriangleAlert,
  House,
  Menu,
  FolderKanban,
  GitBranch,
  KeyRound,
  Layers,
  LifeBuoy,
  Search,
  ShieldCheck,
  Terminal,
  Webhook,
  Settings,
  Ticket,
  X,
} from "lucide-react";
import { LogoutButton } from "@/components/logout-button";
import type { Project } from "@/lib/types";

type Props = {
  email?: string;
  workspaceName?: string;
  environment: string;
  projects?: Project[];
  projectsUnavailable?: boolean;
  supportStaff?: boolean;
  memberships?: { account_id: string; account_name: string; role: string }[];
};
type NavItem = {
  label: string;
  icon: ReactNode;
  href: string;
  active?: boolean;
};

export function DashboardSidebar({
  email,
  workspaceName,
  environment,
  projects = [],
  projectsUnavailable = false,
  supportStaff = false,
  memberships = [],
}: Props) {
  const pathname = usePathname();
  const router = useRouter();
  const query = useSearchParams();
  const [expanded, setExpanded] = useState(false);
  const match = pathname.match(
    /^\/dashboard\/projects\/([a-f\d-]{36})(?:\/|$)/i,
  );
  const workspaceMatch = pathname.match(/^\/dashboard\/workspaces\/([a-f\d-]{36})(?:\/|$)/i);
  const requestedProject = match?.[1] ?? query.get("project");
  const eligibleProjects = workspaceMatch ? projects.filter(project => project.account_id === workspaceMatch[1]) : projects;
  const activeProject = (requestedProject ? eligibleProjects.find(project => project.id.toLowerCase() === requestedProject.toLowerCase()) : undefined)
    ?? (!match && pathname !== "/dashboard" ? eligibleProjects[0] : eligibleProjects.length === 1 ? eligibleProjects[0] : undefined);
  const contextQuery = activeProject ? "?project=" + encodeURIComponent(activeProject.id) : "";
  const projectBase = activeProject
    ? "/dashboard/projects/" + activeProject.id
    : "";
  const projectPath = match ? "/dashboard/projects/" + match[1] : "";
  const workspace = memberships.find(member => member.account_id === (workspaceMatch?.[1] ?? activeProject?.account_id ?? query.get("workspace"))) ?? memberships.find(member => member.role === "owner") ?? memberships[0];
  const accountName = workspace?.account_name || activeProject?.account_name || workspaceName || "Hookstride";
  const workspaceSettings = workspace ? "/dashboard/workspaces/" + workspace.account_id + "/settings" + contextQuery : "";
  const projectName = projectsUnavailable ? "Projects unavailable" : activeProject?.name || "All projects";
  const role = activeProject?.role ?? "";
  const overview: NavItem = {
    label: "Overview",
    icon: <House />,
    href: projectBase || "/dashboard",
    active: pathname === "/dashboard" || Boolean(projectPath && pathname === projectPath),
  };
  const route = (suffix: string) => projectBase + suffix;
  const canTest = activeProject?.is_active && ["owner", "admin", "developer"].includes(role);
  const groups: { label: string; items: NavItem[] }[] = projectBase ? [
    { label: "Observability & Delivery", items: [
      overview,
      { label: "Delivery logs", icon: <Search />, href: route("/events") },
      { label: "Issues", icon: <TriangleAlert />, href: route("/issues") },
      ...(canTest ? [{ label: "Test Webhook Studio", icon: <Terminal />, href: route("/test-studio") }] : []),
    ] },
    { label: "Routing & Endpoints", items: [
      { label: "Sources", icon: <Inbox />, href: route("/sources"),
        active: pathname === route("/incoming") || pathname === route("/sources") || pathname.startsWith(route("/sources/")) },
      { label: "Destinations", icon: <Webhook />, href: route("/destinations") },
      { label: "Connections", icon: <GitBranch />, href: route("/connections") },
      { label: "Customer Portal", icon: <Layers />, href: route("/customer-portal") },
    ] },
    { label: "Operations & Support", items: [
      { label: "Analytics", icon: <ChartNoAxesColumn />, href: route("/analytics") },
      ...(role === "owner" ? [{ label: "Alerts", icon: <Bell />, href: route("/alerts") }] : []),
      { label: "Support & Docs", icon: <LifeBuoy />, href: "/support" },
    ] },
    { label: "Administration", items: [
      { label: "Projects", icon: <FolderKanban />, href: "/dashboard", active: pathname === "/dashboard" },
      { label: "Project settings", icon: <Settings />, href: route("/settings"),
        active: (pathname === route("/settings") && query.get("tab") !== "keys") || pathname.startsWith(route("/settings/")) },
      { label: "API Keys", icon: <KeyRound />, href: route("/settings?tab=keys"),
        active: pathname === route("/settings") && query.get("tab") === "keys" },
      ...(["owner", "admin"].includes(role) ? [{ label: "Team", icon: <FolderKanban />, href: route("/team") }] : []),
      ...(role === "owner" ? [{ label: "Billing", icon: <CreditCard />, href: route("/billing") }] : []),
    ] },
  ] : [];
  // Account-level pages are not scoped to the open project, so they sit in
  // their own group instead of between project items.
  const accountItems: NavItem[] = [
    ...(workspaceSettings ? [{ label: "Workspace settings", icon: <Settings />, href: workspaceSettings, active: Boolean(workspaceMatch && pathname.endsWith("/settings")) }] : []),
    ...(supportStaff
      ? [
          {
            label: "Support inbox",
            icon: <Ticket />,
            href: "/dashboard/support",
          },
        ]
      : []),
    {
      label: "Account settings",
      icon: <Settings />,
      href: "/dashboard/account" + contextQuery,
      active: pathname.startsWith("/dashboard/account") && query.get("tab") !== "security",
    },
    {
      label: "Security",
      icon: <ShieldCheck />,
      href: "/dashboard/account?tab=security" + (activeProject ? "&project=" + encodeURIComponent(activeProject.id) : ""),
      active: pathname === "/dashboard/account" && query.get("tab") === "security",
    },
  ];
  function selected(item: NavItem) {
    if (item.active !== undefined) return item.active;
    const basePath = item.href.split(/[?#]/)[0];
    return Boolean(
      !item.href.includes("#") &&
      basePath !== "/dashboard" &&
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
    <aside className="console-sidebar" onKeyDown={(event) => {
      if (!expanded) return;
      const button = event.currentTarget.querySelector<HTMLButtonElement>("[data-hs-dashboard-menu]");
      if (event.key === "Escape") {
        event.preventDefault();
        setExpanded(false);
        button?.focus();
      }
    }}>
      <Link
        className="console-brand"
        href="/dashboard"
        aria-label="Hookstride dashboard"
      >
        <span className="hs-dashboard-monogram" aria-hidden="true">HS</span>
        <span className="hs-dashboard-brand-text">
          <strong>Hookstride</strong>
          <small>Webhook Infrastructure</small>
        </span>
      </Link>
      {/* The dashboard owns its drawer state; do not bind the legacy menu script. */}
      <button
        className="console-mobile-menu"
        data-hs-dashboard-menu=""
        type="button"
        aria-controls="hs-dashboard-navigation"
        aria-expanded={expanded}
        aria-label="Toggle workspace navigation"
        onClick={() => setExpanded((value) => !value)}
      >
        {expanded ? (
          <X size={18} aria-hidden="true" />
        ) : (
          <Menu size={18} aria-hidden="true" />
        )}
        <span className="mobile-menu-text">Menu</span>
      </button>
      {expanded && <button type="button" className="hs-sidebar-curtain" tabIndex={-1}
        aria-label="Close workspace navigation" onClick={() => setExpanded(false)} />}
      <div className={"hs-sidebar-body" + (expanded ? " is-open" : "")}>
        <div className="hs-sidebar-context">
          <div className="hs-sidebar-context-label">Environment</div>
          <div className="hs-environment-chip" data-environment={environment}>
            <i aria-hidden="true" /> {environment === "Testing" ? "Development" : environment}
          </div>
          <Link href="/dashboard-test" onClick={() => setExpanded(false)} className="hs-sidebar-workspace-link">Open Test Mode</Link>
          <div className="hs-sidebar-context-label">Active Project</div>
          {eligibleProjects.length > 1 ? (
            <div className="hs-project-picker"><select aria-label="Choose project" value={activeProject?.id ?? ""}
              onChange={(event) => {
                if (event.target.value) router.push("/dashboard/projects/" + event.target.value);
                setExpanded(false);
              }}>
              <option value="" disabled>Choose project</option>
              {eligibleProjects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}
            </select></div>
          ) : <strong className="hs-sidebar-project">{projectName}</strong>}
          <Link href={workspace ? "/dashboard?workspace=" + encodeURIComponent(workspace.account_id) : "/dashboard"}
            onClick={() => setExpanded(false)} className="hs-sidebar-workspace-link">{accountName}</Link>
        </div>
        <nav className={"console-nav" + (expanded ? " is-open" : "")}
          aria-label="Workspace navigation" id="hs-dashboard-navigation">
        {!projectBase && <div role="group" aria-labelledby="nav-project-label">
          <span id="nav-project-label" className="nav-group-label">Workspace</span>
          {renderItem(overview)}
          {renderItem({ label: "Support & Docs", icon: <LifeBuoy />, href: "/support" })}
        </div>}
        {groups.map((group, index) => (
          <div role="group" aria-labelledby={"nav-project-group-" + index} key={group.label}>
            <span id={"nav-project-group-" + index} className="nav-group-label">{group.label}</span>
            {group.items.map(renderItem)}
          </div>
        ))}
        <div role="group" aria-labelledby="nav-account-label">
          <span id="nav-account-label" className="nav-group-label">
            Account
          </span>
          {accountItems.map(renderItem)}
        </div>
      </nav>
      <div className="console-sidebar-bottom">
        {activeProject && (
          <div className="hs-sidebar-plan">
            <span>{activeProject.subscription?.plan_code ? activeProject.subscription.plan_code.toUpperCase() + " allowance" : "Workspace allowance"}</span>
            <Link href={projectBase + (role === "owner" ? "/billing" : "")} onClick={() => setExpanded(false)}>View usage</Link>
          </div>
        )}
        <span className="account-email">{email || "Your account"}</span>
        <LogoutButton />
      </div>
      </div>
    </aside>
  );
}
