import Link from "next/link";
import { ArrowRight } from "lucide-react";
import { redirect } from "next/navigation";
import { Suspense } from "react";

import { DashboardNoProjects } from "@/components/dashboard-reference-states";
import { CreateWorkspace } from "@/components/create-workspace";
import { CreateProject } from "@/components/create-project";
import { ProjectIdentifier } from "@/components/project-identifier";

import { djangoFetch } from "@/lib/backend";
import {
  dashboardProfile,
  dashboardProjects,
  type DashboardMembership,
} from "@/lib/dashboard-data";
import { parseProjectAllowance, projectAllowanceText } from "@/lib/project-allowance";
import { readDeliveryMetrics } from "@/lib/delivery-metrics";
import { sessionToken } from "@/lib/session";
import type { Project } from "@/lib/types";

export const metadata = { title: "Projects" };

function titleCase(value: string | null | undefined, fallback: string) {
  return value ? value.charAt(0).toUpperCase() + value.slice(1) : fallback;
}

async function ProjectHealthLine({
  projectId,
  token,
}: {
  projectId: string;
  token: string;
}) {
  const response = await djangoFetch(
    "/control/v2/projects/" + projectId + "/delivery-metrics/?days=1",
    { signal: AbortSignal.timeout(3000) },
    token,
  ).catch(() => null);
  const metrics = await readDeliveryMetrics(response);
  if (!metrics) return null;
  const { total, failed } = metrics.events;
  if (total === 0)
    return (
      <p className="workspace-muted project-health">
        No events in the last 24 hours
      </p>
    );
  return (
    <p
      className={
        "project-health " +
        (failed > 0 ? "delivery-health-warning" : "workspace-muted")
      }
    >
      Last 24 hours: {total.toLocaleString()} {total === 1 ? "event" : "events"}{" "}
      · {failed.toLocaleString()} failed
    </p>
  );
}

export default async function DashboardPage({ searchParams }: {
  searchParams: Promise<{ workspace?: string | string[]; view?: string | string[] }>;
}) {
  const token = await sessionToken();
  if (!token) redirect("/login");
  let projects: Project[] = [];
  let loadError = false;
  let unauthorized = false;
  let memberships: DashboardMembership[] = [];
  try {
    const [response, profile] = await Promise.all([
      dashboardProjects(token),
      dashboardProfile(token),
    ]);
    unauthorized = response.status === 401 || profile.status === 401;
    if (!response.data || !Array.isArray(profile.data?.memberships)) loadError = true;
    else {
      projects = response.data;
      memberships = profile.data.memberships;
    }
  } catch {
    loadError = true;
  }
  if (unauthorized) redirect("/login");
  const needsFirstWorkspace = memberships.length === 0 && projects.length === 0;
  const { workspace, view } = await searchParams;
  const selectedWorkspace = memberships.find(member => member.account_id === workspace) ?? (memberships.length === 1 ? memberships[0] : undefined);
  const visibleProjects = selectedWorkspace
    ? projects.filter(project => project.account_id === selectedWorkspace.account_id)
    : projects;
  // Existing settings use a project route to authorize access. Only link a
  // project from the selected workspace with the same permissions as the route.

  const billingProject = selectedWorkspace?.role === "owner"
    ? visibleProjects.find(project => project.role === "owner")
    : undefined;
  const scopedMemberships = selectedWorkspace ? [selectedWorkspace] : memberships;
  const managedWorkspaces = scopedMemberships.filter((member) =>
    ["owner", "admin"].includes(member.role),
  );
  const availableWorkspaces = managedWorkspaces.filter(
    (member) => member.can_create_project !== false &&
      parseProjectAllowance(member.project_allowance)?.remaining_project_slots !== 0,
  );

  const empty = !loadError && !needsFirstWorkspace && visibleProjects.length === 0;
  const scopedUrl = selectedWorkspace
    ? "/dashboard?workspace=" + encodeURIComponent(selectedWorkspace.account_id) + "&"
    : "/dashboard?";
  if (empty && view !== "projects") {
    return <DashboardNoProjects
      workspaceReady
      manageHref={scopedUrl + "view=projects"}
      createHref={availableWorkspaces.length > 0 ? scopedUrl + "view=projects#new-project" : undefined}
    />;
  }

  return (
    <div className="hs-project-index">
      {!loadError && (
        <div className="setup-section">
          <div className="section-line">
            <div>
              <h1>{selectedWorkspace ? selectedWorkspace.account_name : "Projects"}</h1>
              <p className="workspace-muted">
                {selectedWorkspace
                  ? "Viewing projects in this workspace."
                  : needsFirstWorkspace
                    ? "Create a workspace to get started."
                    : "Viewing projects across all your workspaces."}
              </p>
              <p className="section-description">
                Each project keeps its own API keys, destinations and delivery
                logs.
              </p>
            </div>
            {availableWorkspaces.length > 0 && (
              <a className="workspace-button" href="#new-project">Add project</a>
            )}
          </div>
          {memberships.length > 1 && (
            <nav aria-labelledby="workspace-switcher-label" className="hs-workspace-switcher mb-4">
              <h2 id="workspace-switcher-label">Switch workspace</h2>
              <ul className="workspace-actions">
                <li>
                  <Link href="/dashboard" aria-current={selectedWorkspace ? undefined : "page"}>All workspaces</Link>
                </li>
                {memberships.map(member => (
                  <li key={member.account_id}>
                    <Link
                      href={"/dashboard?workspace=" + encodeURIComponent(member.account_id)}
                      aria-current={member === selectedWorkspace ? "page" : undefined}
                    >
                      {member.account_name}
                    </Link>
                  </li>
                ))}
              </ul>
            </nav>
          )}
          {(selectedWorkspace || billingProject) && (
            <section className="hs-workspace-switcher mb-4" aria-labelledby="workspace-settings-label">
              <h2 id="workspace-settings-label">Workspace settings</h2>
              <div className="workspace-actions">
                {selectedWorkspace && <Link href={"/dashboard/workspaces/" + selectedWorkspace.account_id + "/settings"}>Workspace settings</Link>}
                {billingProject && <Link href={"/dashboard/projects/" + billingProject.id + "/billing"}>Billing and plan</Link>}
              </div>
            </section>
          )}
          {needsFirstWorkspace ? (
            <CreateWorkspace initial />
          ) : visibleProjects.length === 0 ? (
            <DashboardNoProjects
              workspaceReady
              createHref={availableWorkspaces.length > 0 ? "#new-project" : undefined}
            />
          ) : (
            <div className="setup-grid">
              {visibleProjects.map((project, index) => (
                <div key={project.id} className="setup-step">
                  <Link
                    href={"/dashboard/projects/" + project.id}
                    className="block"
                  >
                    <span className="hs-project-state" data-active={project.is_active}>
                      <i aria-hidden="true" />
                      {project.is_active ? "Active" : "Paused"}
                    </span>
                    <h2>{selectedWorkspace ? project.name : project.account_name}</h2>
                    <p className="hs-project-card-context">
                      {selectedWorkspace ? "Workspace: " : "Project: "}
                      <strong>{selectedWorkspace ? project.account_name : project.name}</strong>
                    </p>
                    <p>
                      {titleCase(project.role, "Member")} ·{" "}
                      Project plan: {titleCase(project.subscription?.plan_code, "Unconfigured")}
                    </p>
                    {index < 12 && (
                      <Suspense fallback={null}>
                        <ProjectHealthLine
                          projectId={project.id}
                          token={token}
                        />
                      </Suspense>
                    )}
                    <span className="step-link">
                      Open project <ArrowRight size={13} className="inline" />
                    </span>
                  </Link>
                  <ProjectIdentifier
                    id={project.id}
                    name={project.name}
                    className="mt-3"
                  />
                </div>
              ))}
            </div>
          )}
        </div>
      )}
      {loadError && (
        <p role="alert" className="error">
          Projects could not be loaded. The backend may be unavailable.
        </p>
      )}
      {!loadError && memberships.length > 0 && (
        <section className="setup-section" id="new-project">
          <div className="section-line">
            <div>
              <h2>
                {visibleProjects.length ? "Add another project" : "Create a project"}
              </h2>
              <p className="section-description">
                Use a workspace you already have. You don’t need to create a new
                workspace to add another project.
              </p>
            </div>
          </div>
          {managedWorkspaces.some(member => parseProjectAllowance(member.project_allowance)) && (
            <div className="workspace-card mb-4" aria-label="Workspace project capacity">
              <h3>Project capacity</h3>
              {managedWorkspaces.map(member => {
                const allowance = parseProjectAllowance(member.project_allowance);
                return allowance ? <p key={member.account_id} className="workspace-muted" style={{ overflowWrap: "anywhere" }}>
                  <strong>{member.account_name}</strong> · {titleCase(allowance.plan, "Workspace")} · {projectAllowanceText(allowance)}
                </p> : null;
              })}
              <p className="workspace-muted text-sm">Deleted projects do not use slots. If your workspace exceeds its current limit, existing projects remain visible.</p>
            </div>
          )}
          {availableWorkspaces.length > 0 ? (
            <CreateProject workspaces={availableWorkspaces} />
          ) : (
            managedWorkspaces.length > 0 && (
              <p>
                No project slots are available in the workspaces you administer. Review the workspace plan or delete an unused project.
              </p>
            )
          )}
        </section>
      )}
    </div>
  );
}
