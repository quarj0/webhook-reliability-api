"use client";

import Link from "next/link";
import { ChevronRight, Search, Send } from "lucide-react";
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
    : undefined;
  return { pathname, match, project };
}

export function WorkspaceTitle({ projects, inventoryAvailable = true }: { projects: Project[]; inventoryAvailable?: boolean }) {
  const { pathname, match, project } = useWorkspaceContext(projects);
  const query = useSearchParams();
  const workspaceId = query.get("workspace");
  const noProject = pathname === "/dashboard" && inventoryAvailable &&
    !projects.some(item => !workspaceId || item.account_id === workspaceId);
  const section = emptyDashboardSection(query.get("section"));
  const title = match
    ? (match[2] ? sectionTitles[match[2]] ?? "Project" : "Delivery Overview & Telemetry")
    : pathname.includes("/workspaces/") ? "Workspace Settings & Collaborators"
      : pathname.startsWith("/dashboard/account") ? "Account Settings"
      : pathname.startsWith("/dashboard/security") ? "Platform Security"
      : pathname.startsWith("/dashboard/support") ? "Support & Docs"
      : noProject && query.get("view") !== "projects" ? unscopedDashboardSections[section ?? "overview"]
      : "Project Management & Provisioning";

  return (
    <>
      <strong className="hs-console-heading" title={title}>{title}</strong>
      {noProject && <span className="hs-console-project-slug hs-no-project-slug">no-project</span>}
      {project && (
        <Link className="hs-console-project-slug"
          href={"/dashboard?workspace=" + encodeURIComponent(project.account_id)}
          title={project.account_name}
        >
          {project.slug}
          <ChevronRight size={11} aria-hidden="true" />
        </Link>
      )}
    </>
  );
}

export function DashboardQuickActions({ projects, inventoryAvailable = true }: { projects: Project[]; inventoryAvailable?: boolean }) {
  const { project, pathname } = useWorkspaceContext(projects);
  const query = useSearchParams();
  const workspaceId = query.get("workspace");
  const empty = inventoryAvailable && pathname === "/dashboard" &&
    !projects.some(item => !workspaceId || item.account_id === workspaceId);
  if (!project?.is_active && !empty) return null;
  const base = project ? "/dashboard/projects/" + project.id : "";
  const scope = workspaceId ? "/dashboard?workspace=" + encodeURIComponent(workspaceId) + "&" : "/dashboard?";
  const canTest = empty || ["developer", "admin", "owner"].includes(project?.role ?? "");
  return (
    <>
      <Link className="hs-dashboard-log-search" href={empty ? scope + "section=events" : base + "/events"}>
        <Search size={14} aria-hidden="true" /> <span>Search event logs</span>
      </Link>
      {canTest && (
        <Link className="hs-dashboard-test-action" href={empty ? scope + "section=test-studio" : base + "/test-studio"} aria-label="Send test event">
          <Send size={14} aria-hidden="true" /> <span>Send Test Event</span>
        </Link>
      )}
    </>
  );
}
