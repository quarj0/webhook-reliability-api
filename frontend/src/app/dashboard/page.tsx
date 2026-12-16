import Link from "next/link";
import { CreditCard, Plus, Trash2 } from "lucide-react";
import { redirect } from "next/navigation";
import { Suspense } from "react";

import { DashboardFeatureUnavailable, DashboardNoProjects } from "@/components/dashboard-reference-states";
import { DashboardProjectListHeader, DashboardProjectCard } from "@/components/dashboard-project-cards";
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
  searchParams: Promise<{ workspace?: string | string[]; view?: string | string[]; section?: string | string[] }>;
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
  const { workspace, view, section } = await searchParams;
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

  const selectedAllowance = parseProjectAllowance(selectedWorkspace?.project_allowance);
  const projectHeading = selectedAllowance?.active_project_limit != null ? `Workspace Projects (${visibleProjects.length} / ${selectedAllowance.active_project_limit})` : "Workspace Projects";
  const empty = !loadError && !needsFirstWorkspace && visibleProjects.length === 0;
  const scopedUrl = selectedWorkspace
    ? "/dashboard?workspace=" + encodeURIComponent(selectedWorkspace.account_id) + "&"
    : "/dashboard?";
  if (empty && section === "billing" && view !== "projects") {
    return <DashboardFeatureUnavailable
      title="Billing & Quota"
      description="Create or open a project to view its workspace billing and event allowance."
      icon={CreditCard}
    />;
  }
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
          <DashboardProjectListHeader
            title={needsFirstWorkspace ? "Projects" : projectHeading}
            titleLevel={1}
            description={needsFirstWorkspace ? "Create a workspace to get started." : "Each project has its own inbound sources, destinations and delivery history."}
            action={availableWorkspaces.length > 0
              ? <a className="hs-project-create-action" href="#new-project" aria-label="Add project"><Plus size={14} aria-hidden="true" /> New Project</a>
              : !needsFirstWorkspace && <button className="hs-project-create-action" type="button" disabled
                  title="Project creation is unavailable for this workspace or permission level"><Plus size={14} aria-hidden="true" /> New Project <small>Unavailable</small></button>}
          />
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
              {selectedWorkspace && <p className="workspace-muted">{selectedWorkspace.account_name}</p>}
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
            <div className="hs-project-reference-grid setup-grid">
              {visibleProjects.map((project, index) => {
                const projectHref = "/dashboard/projects/" + project.id;
                return <DashboardProjectCard key={project.id} name={project.name} environment={project.is_active ? "Live" : "Paused"}
                  mainHref={projectHref}
                  context={<p className="hs-project-card-context">Workspace: <strong>{project.account_name}</strong></p>}
                  action={project.role === "owner" ? <Link href={projectHref + "/settings#delete-project-heading"}
                    className="hs-project-card-delete" aria-label={"Delete " + project.name}><Trash2 size={14} aria-hidden="true" /></Link>
                    : <button type="button" className="hs-project-card-delete" disabled title="Only a project owner can delete it" aria-label={"Delete " + project.name + " unavailable"}><Trash2 size={14} aria-hidden="true" /></button>}
                  identifier={<ProjectIdentifier id={project.id} name={project.name} className="mt-2"/>}
                  metadata={[
                    <><span>Workspace &amp; Access</span>{project.account_name} · {titleCase(project.role, "Member")}</>,
                    <><span>Plan &amp; Recent Usage</span>{titleCase(project.subscription?.plan_code, "Unconfigured")}
                      {index < 12 && <Suspense fallback={null}><ProjectHealthLine projectId={project.id} token={token} /></Suspense>}</>,
                  ]}
                />;
              })}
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
