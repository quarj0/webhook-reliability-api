import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { isDeliveryID } from "@/lib/activity-read";
import { djangoFetch } from "@/lib/backend";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { sessionToken } from "@/lib/session";
import type { ApiKey, Project, Usage } from "@/lib/types";
import { ProjectRecoverySettings, type RecoverySettings } from "@/components/project-recovery-settings";
import { ProjectGeneralSettings } from "@/components/project-general-settings";
import { TeamManager } from "@/components/team-manager";
import type { TeamResponse } from "@/lib/console-entities";
import { KeyManager } from "@/components/key-manager";
import { DeleteProject } from "@/components/delete-project";
import { parseActiveApiKeyLimit } from "@/lib/api-key-capacity";
import styles from "./settings.module.css";

export const metadata = { title: "Project settings" };

const tabs = [
  { id: "general", label: "General" },
  { id: "access", label: "Access" },
  { id: "usage", label: "Usage" },
  { id: "keys", label: "API keys" },
  { id: "recovery", label: "Recovery" },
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
  const canDelete = owner && response?.headers.get("allow")?.split(",").some(method => method.trim() === "DELETE");
  const root = "/control/v1/projects/" + projectId + "/";
  const keys = active === "keys" ? await boundedBackendRead(
    signal => djangoFetch(root + "api-keys/", { signal }, token),
    async result => {
      const rows: unknown = await result.json();
      return Array.isArray(rows) ? { rows: rows as ApiKey[], limit: parseActiveApiKeyLimit(result.headers.get("X-Hookstride-Active-Api-Key-Limit")), observedAt: Date.now() } : null;
    },
  ) : null;
  const team = active === "access" && canManageTeam ? await boundedBackendRead<TeamResponse>(signal => djangoFetch("/control/v1/workspaces/" + project.account_id + "/team/", {signal}, token), result => result.json()) : null;
  const recovery = active === "recovery" ? await boundedBackendRead<RecoverySettings>(signal=>djangoFetch(root+"recovery-settings/",{signal},token),result=>result.json()) : null;
  const usage = active === "usage" ? await boundedBackendRead<Usage>(
    signal => djangoFetch(root + "usage/", { signal }, token), result => result.json(),
  ) : null;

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
            {canManageTeam && <ProjectGeneralSettings key={project.name + ":" + project.slug} id={project.id} name={project.name} slug={project.slug}/>}
            <dl className={styles.details}>
              <dt>Project</dt><dd>{project.name}</dd>
              <dt>Workspace</dt><dd>{project.account_name}</dd>
              <dt>Project ID</dt><dd><code>{project.id}</code></dd>
              <dt>Status</dt><dd>{project.is_active ? "Active" : "Inactive"}</dd>
            </dl>

          </>
        )}
        {active === "access" && (
          <>
            <p>Your role: <strong>{typeof role === "string" && role ? role : "Not reported"}</strong></p>
            <p>Project access follows workspace membership and roles. Changes here apply to the workspace’s projects.</p>
            {canManageTeam && (team?.data ? <TeamManager initial={team.data}/> : <p role="alert">Access management is temporarily unavailable.</p>)}
          </>
        )}
        {active === "usage" && (
          <>
            {usage?.data ? <dl className={styles.details}>
              <dt>Effective plan</dt><dd>{usage.data.allowance?.effective_plan ?? usage.data.subscription?.plan_code ?? "Not reported"}</dd>
              <dt>Event allowance</dt><dd>{usage.data.allowance?.event_quota ?? usage.data.current?.event_quota ?? "Not reported"}</dd>
              <dt>Events remaining</dt><dd>{usage.data.allowance?.events_remaining ?? usage.data.current?.events_remaining ?? "Not reported"}</dd>
              {usage.data.allowance?.flex_credits_remaining != null && <><dt>Flex credits remaining</dt><dd>{usage.data.allowance.flex_credits_remaining}</dd></>}
              <dt>Events delivered</dt><dd>{usage.data.current?.events_delivered ?? "Not reported"}</dd>
              <dt>Events failed</dt><dd>{usage.data.current?.events_failed ?? "Not reported"}</dd>
            </dl> : <p role="alert">Usage is temporarily unavailable.</p>}
          </>
        )}
        {active === "recovery" && (recovery?.data ? <ProjectRecoverySettings projectId={projectId} initial={recovery.data} canManage={["owner","admin","developer"].includes(role ?? "")}/> : <p role="alert">Recovery settings are temporarily unavailable.</p>)}
        {active === "keys" && (
          <>
            {keys?.data ? <KeyManager projectId={projectId} initialKeys={keys.data.rows} activeLimit={keys.data.limit} observedAt={keys.data.observedAt} canManage={["owner", "admin", "developer"].includes(role ?? "")} /> : <p role="alert">API keys could not be loaded.</p>}
          </>
        )}
      </section>
      {active === "general" && canDelete ? <DeleteProject id={project.id} name={project.name} /> : null}
    </div>
  );
}
