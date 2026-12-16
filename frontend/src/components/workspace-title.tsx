"use client";

import Link from "next/link";
import { ChevronRight, Search, Send } from "lucide-react";
import { usePathname, useSearchParams } from "next/navigation";
import type { Project } from "@/lib/types";

const sectionTitles: Record<string, string> = {
  events: "Delivery Inspector",
  issues: "Dead Letter Queue & Outage Recovery",
  "test-studio": "Interactive Test Webhook Studio",
  sources: "Inbound Webhook Sources",
  incoming: "Inbound Webhook Sources",
  destinations: "Outbound Destinations & Health",
  connections: "Conditional Routing & Payload Transforms",
  "customer-portal": "Customer-Facing Webhook Portal",
  alerts: "Failure Alerts & Notification Channels",
  analytics: "Delivery Analytics",
  settings: "Project Settings",
  team: "Workspace & Team",
  billing: "Billing, Prepaid Credits & Plan Quota",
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
  const title = match
    ? (match[2] ? sectionTitles[match[2]] ?? "Project" : "Delivery Overview & Telemetry")
    : pathname.includes("/workspaces/") ? "Workspace Settings"
      : pathname.startsWith("/dashboard/account") ? "Account Settings"
      : pathname.startsWith("/dashboard/security") ? "Platform Security"
      : pathname.startsWith("/dashboard/support") ? "Support & Docs"
      : noProject && query.get("view") !== "projects" ? "Delivery Overview & Telemetry"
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

export function DashboardQuickActions({ projects }: { projects: Project[] }) {
  const { project } = useWorkspaceContext(projects);
  if (!project?.is_active) return null;
  const base = "/dashboard/projects/" + project.id;
  const canTest = ["developer", "admin", "owner"].includes(project.role ?? "");
  return (
    <>
      <Link className="hs-dashboard-log-search" href={base + "/events"}>
        <Search size={14} aria-hidden="true" /> <span>Search event logs</span>
      </Link>
      {canTest && (
        <Link className="hs-dashboard-test-action" href={base + "/test-studio"} aria-label="Send test event">
          <Send size={14} aria-hidden="true" /> <span>Send Test Event</span>
        </Link>
      )}
    </>
  );
}
