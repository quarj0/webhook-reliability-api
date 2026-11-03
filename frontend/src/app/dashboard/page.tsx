import Link from "next/link";
import { ArrowRight, Boxes, CheckCircle2 } from "lucide-react";
import { redirect } from "next/navigation";

import { CreateProject } from "@/components/create-project";

import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { Project } from "@/lib/types";

export default async function DashboardPage() {
  const token = await sessionToken();
  if (!token) redirect("/login");
  let projects: Project[] = [];
  let loadError = false;
  let unauthorized = false;
  let memberships: {
    account_id: string;
    account_name: string;
    role: string;
  }[] = [];
  try {
    const [response, profile] = await Promise.all([
      djangoFetch("/control/v1/projects/", {}, token),
      djangoFetch("/control/v1/me/", {}, token),
    ]);
    unauthorized = response.status === 401 || profile.status === 401;
    if (!response.ok || !profile.ok) loadError = true;
    else {
      projects = (await response.json()) as Project[];
      const data = (await profile.json()) as {
        memberships?: typeof memberships;
      };
      memberships = data.memberships ?? [];
    }
  } catch {
    loadError = true;
  }
  if (unauthorized) redirect("/login");

  const selected = projects[0];
  const base = selected ? "/dashboard/projects/" + selected.id : "";

  return (
    <div>
      <section className="console-hero" id="overview">
        <div>
          <span className="hero-eyebrow">DEVELOPER DASHBOARD</span>
          <h1>
            Make every event count<span>.</span>
          </h1>
          <p>
            Send events from any application—booking confirmations, message
            notifications, task updates, device alerts and more. Hookstride
            reliably delivers webhooks to your backend services.
          </p>
        </div>
        <div className="hero-side">
          <span className="pill">
            <i /> {projects.length}{" "}
            {projects.length === 1 ? "project" : "projects"}
          </span>
          {selected && (
            <Link className="step-link" href={base}>
              Open {selected.name} ↗
            </Link>
          )}
        </div>
      </section>
      {!loadError && (
        <div className="setup-section">
          <div className="section-line">
            <div>
              <span className="kicker">WORKSPACE PROJECTS</span>
              <h2>Choose a project</h2>
            </div>
          </div>
          <p className="setup-explainer">
            Workspaces can contain multiple projects. Open a project to manage
            its destinations, API keys, delivery history, team and billing.{" "}
          </p>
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
                <Link
                  href={"/dashboard/projects/" + project.id}
                  key={project.id}
                  className="setup-step"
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
                    {project.account_name} · {project.role || "Member"} ·{" "}
                    {project.subscription?.plan_code || "Free"}
                  </p>
                  <span className="step-link">
                    Open project <ArrowRight size={13} className="inline" />
                  </span>
                </Link>
              ))}
            </div>
          )}
        </div>
      )}
      {!loadError && (
        <section className="setup-section">
          <div className="section-line">
            <div>
              <span className="kicker">GET STARTED</span>
              <h2>Three steps to your first webhook</h2>
            </div>
            <span className="muted">Requires a receiving URL</span>
          </div>
          <div className="setup-grid">
            <Link
              className="setup-step"
              href={base ? base + "/destinations" : "/dashboard"}
            >
              <span className="step-index">01</span>
              <h3>Add a destination</h3>
              <p>Register a URL that accepts signed HTTP POST requests.</p>
              <span className="step-link">Add your URL ↗</span>
            </Link>
            <Link
              className="setup-step"
              href={base ? base + "#keys" : "/dashboard"}
            >
              <span className="step-index">02</span>
              <h3>Get your API key</h3>
              <p>Keep the project key in your backend secrets.</p>
              <span className="step-link">Manage API keys ↗</span>
            </Link>
            <Link className="setup-step" href="/docs#send-events">
              <span className="step-index">03</span>
              <h3>Send your first event</h3>
              <p>
                Send one authenticated request. We handle delivery and retries.
              </p>
              <span className="step-link">See example ↗</span>
            </Link>
          </div>
        </section>
      )}
      {loadError && (
        <p role="alert" className="error">
          Projects could not be loaded. Please refresh the page later.
        </p>
      )}
      {!loadError && (
        <section className="setup-section" id="new-project">
          <div className="section-line">
            <div>
              <span className="kicker">WORKSPACE</span>
              <h2>Add another project</h2>
            </div>
          </div>
          <CreateProject
            workspaces={memberships.filter((member) =>
              ["owner", "admin"].includes(member.role),
            )}
          />
        </section>
      )}
    </div>
  );
}
