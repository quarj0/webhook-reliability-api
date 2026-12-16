"use client";

import { DashboardTopbarActions, LiveDashboardMenuButton } from "@/components/dashboard-topbar-controls";
import { usePathname, useSearchParams } from "next/navigation";
import { emptyDashboardSection, unscopedDashboardSections } from "@/lib/dashboard-sections";
import type { Project } from "@/lib/types";

const sectionTitles: Record<string, string> = {
  ...unscopedDashboardSections,
  incoming: unscopedDashboardSections.sources,
  team: "Workspace Settings & Collaborators",
};

function useWorkspaceContext(projects: Project[]) {
  const pathname = usePathname();
  const query = useSearchParams();
  const match = pathname.match(/^\/dashboard\/projects\/([a-f\d-]{36})(?:\/([^/]+))?/i);
  const id = match?.[1] ?? query.get("project");
  const project = id
    ? projects.find((item) => item.id.toLowerCase() === id.toLowerCase())
    : (projects.filter(item => !query.get("workspace") || item.account_id === query.get("workspace")).length === 1
      ? projects.find(item => !query.get("workspace") || item.account_id === query.get("workspace")) : undefined);
  return { pathname, match, project };
}

export function WorkspaceTitle({ projects, inventoryAvailable = true }: { projects: Project[]; inventoryAvailable?: boolean }) {
  const { pathname, match, project } = useWorkspaceContext(projects);
  const query = useSearchParams();
  const workspaceId = query.get("workspace");
  const noProject = inventoryAvailable &&
    !projects.some(item => !workspaceId || item.account_id === workspaceId);
  const section = emptyDashboardSection(query.get("section"));
  const title = match
    ? (match[2] ? sectionTitles[match[2]] ?? "Project" : "Delivery Overview & Telemetry")
    : pathname.includes("/workspaces/") ? "Workspace Settings & Collaborators"
      : pathname.startsWith("/dashboard/account") ? "Account Settings"
      : pathname.startsWith("/dashboard/security") ? "Platform Security"
      : pathname.startsWith("/dashboard/help") ? "AI Troubleshooting & Support Tickets"
      : pathname.startsWith("/dashboard/support") ? "Support inbox"
      : pathname === "/dashboard" && noProject && query.get("view") !== "projects" ? unscopedDashboardSections[section ?? "overview"]
      : "Project Management & Provisioning";

  return (
    <>
      <strong className="hs-console-heading" title={title}>{title}</strong>
      {noProject && <span className="hs-console-project-slug hs-no-project-slug">no-project</span>}
      {project && <span className="hs-console-project-slug" title={project.account_name}>{project.slug}</span>}
    </>
  );
}

export function DashboardQuickActions({ projects, inventoryAvailable = true, email }: { projects: Project[]; inventoryAvailable?: boolean; email: string }) {
  const { project, pathname } = useWorkspaceContext(projects);
  const query = useSearchParams();
  const workspaceId = query.get("workspace") ?? pathname.match(/^\/dashboard\/workspaces\/([^/]+)/)?.[1];
  const empty = inventoryAvailable && !projects.some(item => !workspaceId || item.account_id === workspaceId);
  const base = project ? "/dashboard/projects/" + project.id : "";
  const scope = workspaceId ? "/dashboard?workspace=" + encodeURIComponent(workspaceId) + "&" : "/dashboard?";
  const canTest = empty || Boolean(project?.is_active && ["developer", "admin", "owner"].includes(project.role ?? ""));
  return <DashboardTopbarActions
    search={empty ? { href: scope + "section=events" } : project?.is_active ? { href: base + "/events" } : {}}
    test={canTest ? { href: empty ? scope + "section=test-studio" : base + "/test-studio" } : {}}
    account={{ href: "/dashboard/account" + (project ? "?project=" + encodeURIComponent(project.id) : "") }}
    accountName={email}
    mobileMode={<LiveDashboardMenuButton mode="live" />}
  />;
}
