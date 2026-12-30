"use client";

import Image from "next/image";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState, type ReactNode } from "react";
import {
  Activity,
  ArrowUpRight,
  Bell,
  ChartNoAxesColumn,
  CreditCard,
  Inbox,
  TriangleAlert,
  House,
  Menu,
  Plug2,
  Settings,
  Ticket,
  X,
} from "lucide-react";
import { LogoutButton } from "@/components/logout-button";
import type { Project } from "@/lib/types";

type Props = {
  email?: string;
  workspaceName?: string;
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
    ?? (requestedProject ? undefined : !match && pathname !== "/dashboard" ? eligibleProjects[0] : eligibleProjects.length === 1 ? eligibleProjects[0] : undefined);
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
  const groups: { label: string; items: NavItem[] }[] = projectBase ? [
    { label: "Configure", items: [
      { label: "Sources", icon: <Inbox />, href: route("/sources"),
        active: pathname === route("/incoming") || pathname === route("/sources") || pathname.startsWith(route("/sources/")) },
      { label: "Destinations", icon: <ArrowUpRight />, href: route("/destinations") },
      { label: "Connections", icon: <Plug2 />, href: route("/connections") },
    ] },
    { label: "Inspector", items: [
      { label: "Issues", icon: <TriangleAlert />, href: route("/issues") },
      { label: "Delivery logs", icon: <Activity />, href: route("/events") },
      { label: "Dead-letter queue", icon: <TriangleAlert />, href: route("/dead-letter") },
      { label: "Analytics", icon: <ChartNoAxesColumn />, href: route("/analytics") },
      ...(role === "owner" ? [
        { label: "Alerts", icon: <Bell />, href: route("/alerts") },
      ] : []),
    ] },
    { label: "Settings", items: [
      { label: "Project settings", icon: <Settings />, href: route("/settings") },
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
      active: pathname.startsWith("/dashboard/account"),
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
    <aside className="console-sidebar">
      <Link
        className="console-brand"
        href="/dashboard"
        aria-label="Hookstride dashboard"
      >
        <Image
          className="hs-dashboard-mark"
          src="/mark.svg"
          width={32}
          height={32}
          alt=""
        />
        <strong>Hookstride</strong>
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
        {expanded ? (
          <X size={18} aria-hidden="true" />
        ) : (
          <Menu size={18} aria-hidden="true" />
        )}
        <span className="mobile-menu-text">Menu</span>
      </button>
      <div className="sidebar-workspace">
        <span className="workspace-avatar" aria-hidden="true">
          {accountName.slice(0, 1).toUpperCase()}
        </span>
        <span className="hs-workspace-id">
          <strong>{accountName}</strong>
          <small>{projectName}</small>
        </span>
      </div>
      <nav
        className={"console-nav" + (expanded ? " is-open" : "")}
        aria-label="Workspace navigation"
        id="workspace-navigation"
      >
        <div role="group" aria-labelledby="nav-project-label">
          <span id="nav-project-label" className="nav-group-label">
            {projectBase ? "Project" : "Workspace"}
          </span>
          {renderItem(overview)}
          {activeProject && renderItem({label:"Projects",icon:<House />,href:"/dashboard",active:pathname==="/dashboard"})}
          {eligibleProjects.length > 1 && <div className="hs-project-picker"><select aria-label="Choose project" value={activeProject?.id ?? ""} onChange={event => {if(event.target.value)router.push("/dashboard/projects/" + event.target.value);setExpanded(false);}}>
            <option value="" disabled>Choose project</option>
            {eligibleProjects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}
          </select></div>}
        </div>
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
        <span className="account-email">{email || "Your account"}</span>
        <LogoutButton />
      </div>
    </aside>
  );
}
