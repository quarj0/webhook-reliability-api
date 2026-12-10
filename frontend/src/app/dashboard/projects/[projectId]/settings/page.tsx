import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { isDeliveryID } from "@/lib/activity-read";
import { djangoFetch } from "@/lib/backend";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { sessionToken } from "@/lib/session";
import type { Project } from "@/lib/types";
import styles from "./settings.module.css";

export const metadata = { title: "Project settings" };

const tabs = [
  { id: "general", label: "General" },
  { id: "access", label: "Access" },
  { id: "usage", label: "Usage" },
  { id: "keys", label: "API keys" },
] as const;

export default async function ProjectSettings({ params, searchParams }: {
  params: Promise<{ projectId: string }>;
  searchParams: Promise<{ tab?: string }>;
}) {
  const [{ projectId }, { tab }] = await Promise.all([params, searchParams]);
  if (!isDeliveryID(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const base = "/dashboard/projects/" + projectId;
  const response = await boundedBackendRead<Project>(
    signal => djangoFetch("/control/v1/projects/" + projectId + "/", { signal }, token),
    result => result.json(),
  );
  if (response?.status === 401) redirect("/login");
  if (response?.status === 404) notFound();
  const project = response?.data;
  if (!project || (typeof project.id !== "string" || project.id.toLowerCase() !== projectId.toLowerCase()) || typeof project.name !== "string" ||
      typeof project.account_name !== "string" || typeof project.is_active !== "boolean") {
    return (
      <section className="workspace-main">
        <h1>Project settings</h1>
        <p role="alert">{response?.status === 403 ? "You don’t have access to this project." : "Project settings are temporarily unavailable."}</p>
      </section>
    );
  }
  const active = tabs.find(item => item.id === tab)?.id ?? "general";
  const role = project.role;
  const owner = role === "owner";
  const canManageTeam = owner || role === "admin";

  return (
    <div className="workspace-main">
      <header className="workspace-heading">
        <div>
          <p className="kicker">{project.account_name} / {project.name}</p>
          <h1>Project settings</h1>
          <p>Manage this project without changing its workspace.</p>
        </div>
      </header>
      <nav aria-label="Project settings" className={styles.tabs}>
        {tabs.map(({ id, label }) => (
          <Link key={id}
            href={base + "/settings" + (id === "general" ? "" : "?tab=" + id)}
            aria-current={active === id ? "page" : undefined}>
            {label}
          </Link>
        ))}
      </nav>
      <section className={"workspace-card " + styles.panel} aria-labelledby="project-settings-section">
        <h2 id="project-settings-section">{tabs.find(item => item.id === active)?.label}</h2>
        {active === "general" && (
          <>
            <dl className={styles.details}>
              <dt>Project</dt><dd>{project.name}</dd>
              <dt>Workspace</dt><dd>{project.account_name}</dd>
              <dt>Project ID</dt><dd><code>{project.id}</code></dd>
              <dt>Status</dt><dd>{project.is_active ? "Active" : "Inactive"}</dd>
            </dl>
            <Link className="text-link" href={base}>Open project overview →</Link>
          </>
        )}
        {active === "access" && (
          <>
            <p>Your role: <strong>{typeof role === "string" && role ? role : "Not reported"}</strong></p>
            {canManageTeam && <Link className="text-link" href={base + "/team"}>Manage team access →</Link>}
          </>
        )}
        {active === "usage" && (
          <>
            <p>See project delivery activity{owner ? " or manage the workspace plan" : ""}.</p>
            <Link className="text-link" href={base + "/analytics"}>Open project analytics →</Link>
            {owner && <Link className="text-link" href={base + "/billing"}>Open workspace billing →</Link>}
          </>
        )}
        {active === "keys" && (
          <>
            <p>Project delivery keys are managed in the project overview.</p>
            <Link className="text-link" href={base + "#keys"}>Open project API keys →</Link>
          </>
        )}
      </section>
    </div>
  );
}
