import Link from "next/link";
import { ArrowRight, Boxes, CheckCircle2 } from "lucide-react";
import { redirect } from "next/navigation";
import { Suspense } from "react";

import { CreateProject } from "@/components/create-project";
import { ProjectIdentifier } from "@/components/project-identifier";

import { djangoFetch } from "@/lib/backend";
import {
  dashboardProfile,
  dashboardProjects,
  type DashboardMembership,
} from "@/lib/dashboard-data";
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
    "/control/v1/projects/" + projectId + "/delivery-metrics/?days=1",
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

export default async function DashboardPage() {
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
    if (!response.data || !profile.data) loadError = true;
    else {
      projects = response.data;
      memberships = profile.data.memberships ?? [];
    }
  } catch {
    loadError = true;
  }
  if (unauthorized) redirect("/login");
  const managedWorkspaces = memberships.filter((member) =>
    ["owner", "admin"].includes(member.role),
  );
  const availableWorkspaces = managedWorkspaces.filter(
    (member) => member.can_create_project !== false,
  );

  return (
    <div>
      {!loadError && (
        <div className="setup-section">
          <div className="section-line">
            <div>
              <span className="kicker">WORKSPACE PROJECTS</span>
              <h1>Choose a project</h1>
              <p className="section-description">
                Each project keeps its own API keys, destinations and delivery
                logs.
              </p>
            </div>
          </div>
          {projects.length === 0 ? (
            <div className="workspace-card">
              <Boxes size={25} />
              <h3>No accessible projects yet</h3>
              <p>
                Create your first project below or ask a workspace administrator
                to invite you.
              </p>
            </div>
          ) : (
            <div className="setup-grid">
              {projects.map((project, index) => (
                <div key={project.id} className="setup-step">
                  <Link
                    href={"/dashboard/projects/" + project.id}
                    className="block"
                  >
                    <span className="step-index">
                      {String(index + 1).padStart(2, "0")}
                    </span>
                    <span className="step-state">
                      <CheckCircle2 size={13} className="inline" />{" "}
                      {project.is_active ? "Active" : "Paused"}
                    </span>
                    <h3>{project.name}</h3>
                    <p>
                      {project.account_name} ·{" "}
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
      {!loadError && (
        <section className="setup-section" id="new-project">
          <div className="section-line">
            <div>
              <span className="kicker">WORKSPACE</span>
              <h2>
                {projects.length ? "Add another project" : "Create a project"}
              </h2>
            </div>
          </div>
          {availableWorkspaces.length > 0 ? (
            <CreateProject workspaces={availableWorkspaces} />
          ) : (
            managedWorkspaces.length > 0 && (
              <p>
                Free workspaces can have one active project. Team and Flex can
                add more.
              </p>
            )
          )}
        </section>
      )}
    </div>
  );
}
