"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import type { ReactNode } from "react";
import {
  Activity,
  Bell,
  ChartNoAxesColumn,
  CreditCard,
  Radio,
  TriangleAlert,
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
import { DashboardBrand, DashboardModeSwitch } from "@/components/dashboard-frame";
import { DashboardRailHeader, DashboardRailGroup, DashboardRailRow, DashboardRailNoProject, dashboardRailLink } from "@/components/dashboard-rail";
import { testModeHref } from "@/lib/dashboard-mode-navigation";
import { emptyDashboardSection } from "@/lib/dashboard-sections";
import { useDashboardDrawer } from "@/components/dashboard-topbar-controls";
import { ThemeToggle } from "@/components/theme-toggle";
import { LogoutButton } from "@/components/logout-button";
import type { Project } from "@/lib/types";

type Props = {
  email?: string;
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
  badge?: string;
};

export function DashboardSidebar({
  email,
  projects = [],
  projectsUnavailable = false,
  supportStaff = false,
  memberships = [],
}: Props) {
  const pathname = usePathname();
  const router = useRouter();
  const query = useSearchParams();
  const { open: expanded, setOpen: setExpanded } = useDashboardDrawer();
  const match = pathname.match(
    /^\/dashboard\/projects\/([a-f\d-]{36})(?:\/|$)/i,
  );
  const workspaceMatch = pathname.match(/^\/dashboard\/workspaces\/([a-f\d-]{36})(?:\/|$)/i);
  const requestedProject = match?.[1] ?? query.get("project");
  const requestedWorkspace = workspaceMatch?.[1] ?? (pathname === "/dashboard" ? query.get("workspace") : null);
  const scope = memberships.find(member => member.account_id === requestedWorkspace)?.account_id;
  const eligibleProjects = scope ? projects.filter(project => project.account_id === scope) : projects;
  const activeProject = (requestedProject ? eligibleProjects.find(project => project.id.toLowerCase() === requestedProject.toLowerCase()) : undefined)
    ?? (!match && pathname !== "/dashboard" ? eligibleProjects[0] : eligibleProjects.length === 1 ? eligibleProjects[0] : undefined);
  const contextQuery = activeProject ? "?project=" + encodeURIComponent(activeProject.id) : "";
  const projectBase = activeProject
    ? "/dashboard/projects/" + activeProject.id
    : "";
  const projectPath = match ? "/dashboard/projects/" + match[1] : "";
  const workspace = memberships.find(member => member.account_id === (workspaceMatch?.[1] ?? activeProject?.account_id ?? query.get("workspace"))) ?? memberships.find(member => member.role === "owner") ?? memberships[0];
  const workspaceSettings = workspace ? "/dashboard/workspaces/" + workspace.account_id + "/settings" + contextQuery : "";
  const empty = !projectsUnavailable && Boolean(workspace) && eligibleProjects.length === 0;
  const section = emptyDashboardSection(query.get("section"));
  const scopePrefix = workspace ? "/dashboard?workspace=" + encodeURIComponent(workspace.account_id) + "&" : "/dashboard?";
  const projectListHref = scopePrefix + "view=projects";
  const atEmptySection = empty && pathname === "/dashboard" && query.get("view") !== "projects";
  const emptySection = (label: string, icon: ReactNode, id: string, badge?: string): NavItem => ({
    label, icon, href: scopePrefix + "section=" + id, badge,
    active: atEmptySection && (section ?? "overview") === id,
  });
  const role = activeProject?.role ?? "";
  const overview: NavItem = {
    label: "Overview",
    icon: <Activity />,
    href: projectBase || "/dashboard",
    active: (pathname === "/dashboard" && query.get("view") !== "projects") || Boolean(projectPath && pathname === projectPath),
  };
  const route = (suffix: string) => projectBase + suffix;
  const canTest = activeProject?.is_active && ["owner", "admin", "developer"].includes(role);
  const groups: { label: string; items: NavItem[] }[] = projectBase ? [
    { label: "Observability & Delivery", items: [
      overview,
      { label: "Delivery Inspector", icon: <Search />, href: route("/events") },
      { label: "DLQ & Auto-Replay", icon: <TriangleAlert />, href: route("/issues") },
      ...(canTest ? [{ label: "Test Webhook Studio", icon: <Terminal />, href: route("/test-studio") }] : []),
    ] },
    { label: "Routing & Endpoints", items: [
      { label: "Inbound Sources", icon: <Radio />, href: route("/sources"),
        active: pathname === route("/incoming") || pathname === route("/sources") || pathname.startsWith(route("/sources/")) },
      { label: "Destinations", icon: <Webhook />, href: route("/destinations") },
      { label: "Routing & Transforms", icon: <GitBranch />, href: route("/connections") },
      { label: "Customer Portal", icon: <Layers />, href: route("/customer-portal"), badge: "Unavailable" },
    ] },
    { label: "Operations & Support", items: [
      { label: "Analytics", icon: <ChartNoAxesColumn />, href: route("/analytics") },
      ...(role === "owner" ? [{ label: "Alerts & Issues", icon: <Bell />, href: route("/alerts") }] : []),
      { label: "Support & Docs", icon: <LifeBuoy />, href: "/dashboard/help" + contextQuery },
    ] },
    { label: "Administration", items: [
      { label: "Projects", icon: <FolderKanban />, href: projectListHref, active: pathname === "/dashboard" && query.get("view") === "projects" },
      { label: "Project settings", icon: <Settings />, href: route("/settings"),
        active: (pathname === route("/settings") && query.get("tab") !== "keys") || pathname.startsWith(route("/settings/")) },
      { label: "API Keys & Security", icon: <KeyRound />, href: route("/settings?tab=keys"),
        active: pathname === route("/settings") && query.get("tab") === "keys" },
      ...(["owner", "admin"].includes(role) ? [{ label: "Workspace & Team", icon: <FolderKanban />, href: workspace ? "/dashboard/workspaces/" + workspace.account_id + "/settings?tab=team&project=" + encodeURIComponent(activeProject!.id) : route("/team"), active: Boolean(workspaceMatch && query.get("tab") === "team") }] : []),
      ...(role === "owner" ? [{ label: "Billing & Quota", icon: <CreditCard />, href: route("/billing") }] : []),
    ] },
  ] : empty ? [
    { label: "Observability & Delivery", items: [
      emptySection("Overview", <Activity />, "overview"),
      emptySection("Delivery Inspector", <Search />, "events"),
      emptySection("DLQ & Auto-Replay", <TriangleAlert />, "issues"),
      emptySection("Test Webhook Studio", <Terminal />, "test-studio"),
    ] },
    { label: "Routing & Endpoints", items: [
      emptySection("Inbound Sources", <Radio />, "sources"),
      emptySection("Destinations", <Webhook />, "destinations"),
      emptySection("Routing & Transforms", <GitBranch />, "connections"),
      emptySection("Customer Portal", <Layers />, "customer-portal", "Unavailable"),
    ] },
    { label: "Operations & Support", items: [
      emptySection("Analytics", <ChartNoAxesColumn />, "analytics"),
      ...(workspace?.role === "owner" ? [emptySection("Alerts & Issues", <Bell />, "alerts")] : []),
      { label: "Support & Docs", icon: <LifeBuoy />, href: "/dashboard/help" + contextQuery },
    ] },
    { label: "Administration", items: [
      { label: "Projects", icon: <FolderKanban />, href: projectListHref, active: pathname === "/dashboard" && query.get("view") === "projects" },
      ...(workspaceSettings ? [{ label: "Workspace & Team", icon: <FolderKanban />, href: workspaceSettings, active: Boolean(workspaceMatch) }] : []),
      emptySection("API Keys & Security", <KeyRound />, "security"),
      ...(workspace?.role === "owner" ? [emptySection("Billing & Quota", <CreditCard />, "billing")] : []),
    ] },
  ] : [];
  // Account-level pages are not scoped to the open project, so they sit in
  // their own group instead of between project items.
  const accountItems: NavItem[] = [
    ...(!empty && workspaceSettings ? [{ label: "Workspace settings", icon: <Settings />, href: workspaceSettings, active: Boolean(workspaceMatch && pathname.endsWith("/settings")) }] : []),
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
      label: "Account Settings",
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
        className={dashboardRailLink + (selected(item) ? " current" : "")}
        aria-current={selected(item) ? "page" : undefined}
        onClick={() => setExpanded(false)}
        onMouseEnter={prefetch}
        onFocus={prefetch}
      >
        <DashboardRailRow icon={item.icon} label={item.label} badge={item.badge} />
      </Link>
    );
  }
  return (
    <aside className="console-sidebar hs-shared-rail" onKeyDown={(event) => {
      if (!expanded) return;
      const button = document.querySelector<HTMLButtonElement>("[data-hs-dashboard-menu]");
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
        <DashboardBrand />
      </Link>
      {expanded && <button type="button" className="hs-sidebar-curtain" tabIndex={-1}
        aria-label="Close workspace navigation" onClick={() => setExpanded(false)} />}
      <div className={"hs-sidebar-body" + (expanded ? " is-open" : "")}>
        <DashboardRailHeader
          settings={<ThemeToggle className="console-theme-toggle" />}
          close={<button type="button" className="hs-topbar-menu" aria-label="Close navigation menu" onClick={() => { setExpanded(false); document.querySelector<HTMLButtonElement>("[data-hs-dashboard-menu]")?.focus(); }}><X size={16} aria-hidden="true" /></button>}
          brand={<Link href="/dashboard" aria-label="Hookstride dashboard"><DashboardBrand /></Link>}
          mode={<DashboardModeSwitch mode="live" href={testModeHref(pathname, query, activeProject?.id, workspace?.account_id)} onSwitch={() => setExpanded(false)} />}
          workspace={workspace && <Link href={"/dashboard?workspace=" + encodeURIComponent(workspace.account_id)} onClick={() => setExpanded(false)}>
            {workspace.account_name}
          </Link>}
          project={projectsUnavailable ? <span className="hs-rail-unavailable">Projects unavailable</span> :
            eligibleProjects.length > 0 ? (
              <select aria-label="Choose project" value={activeProject?.id ?? ""}
                onChange={(event) => {
                  if (event.target.value) router.push("/dashboard/projects/" + event.target.value);
                  setExpanded(false);
                }}>
                <option value="" disabled>Choose project</option>
                {eligibleProjects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}
              </select>
            ) : (
              <Link className="hs-rail-new-project" href={projectListHref} onClick={() => setExpanded(false)}>
                <DashboardRailNoProject />
              </Link>
            )}
        />
        <nav className={"console-nav hs-rail-navigation" + (expanded ? " is-open" : "")}
          aria-label="Workspace navigation" id="hs-dashboard-navigation">
        {!projectBase && !empty && <div role="group" aria-labelledby="nav-project-label">
          <span id="nav-project-label" className="nav-group-label hs-shared-nav-heading">Workspace</span>
          {renderItem(overview)}
          {renderItem({ label: "Support & Docs", icon: <LifeBuoy />, href: "/dashboard/help" + contextQuery })}
        </div>}
        {groups.map(group => <DashboardRailGroup label={group.label} key={group.label}>{group.items.map(renderItem)}</DashboardRailGroup>)}
        <DashboardRailGroup label="Account">{accountItems.map(renderItem)}</DashboardRailGroup>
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
