import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { isDeliveryID } from "@/lib/activity-read";
import { djangoFetch } from "@/lib/backend";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { sessionToken } from "@/lib/session";
import type { ApiKey, Project, Usage } from "@/lib/types";
import { ProjectRecoverySettings, type RecoverySettings } from "@/components/project-recovery-settings";
import { SettingsIdentity } from "@/components/project-general-settings";
import { TeamManager } from "@/components/team-manager";
import type { TeamResponse } from "@/lib/console-entities";
import { KeyManager } from "@/components/key-manager";
import { DeleteProject } from "@/components/delete-project";
import { parseActiveApiKeyLimit } from "@/lib/api-key-capacity";
import styles from "./settings.module.css";
import { ProjectUsage } from "@/components/project-usage";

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
  const workspace = active === "general" && owner ? await boundedBackendRead<{id:string;role:string}>(signal=>djangoFetch("/control/v1/workspaces/"+project.account_id+"/",{signal},token),result=>result.json()) : null;
  const keys = active === "keys" ? await boundedBackendRead(
    signal => djangoFetch(root + "api-keys/", { signal }, token),
    async result => {
      const rows: unknown = await result.json();
      return Array.isArray(rows) ? { rows: rows as ApiKey[], limit: parseActiveApiKeyLimit(result.headers.get("X-Hookstride-Active-Api-Key-Limit")), observedAt: Date.now(), canEdit: result.headers.get("X-Hookstride-API-Key-Edit") === "1" } : null;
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
      <section className={(active === "access" || active === "keys" ? "" : "workspace-card ") + styles.panel} aria-labelledby="project-settings-section">
        <h2 id="project-settings-section">{tabs.find(item => item.id === active)?.label}</h2>
        {active === "general" && (
          <>
            <SettingsIdentity key={project.name+":"+project.slug+":"+project.account_name} id={project.id} name={project.name} slug={project.slug} workspaceId={project.account_id} workspaceName={project.account_name} active={project.is_active} canEditProject={canManageTeam} canEditWorkspace={owner&&workspace?.ok===true&&workspace.data?.role==="owner"&&workspace.data.id===project.account_id}/>

          </>
        )}
        {active === "access" && (
          <>
            <p>Your role: <strong>{typeof role === "string" && role ? role : "Not reported"}</strong></p>
            <p>Project access follows workspace membership and roles. Changes here apply to the workspace’s projects.</p>
            <div className={styles.accessGrid}>
              <div>{canManageTeam && (team?.data ? <TeamManager initial={team.data}/> : <p role="alert">Access management is temporarily unavailable.</p>)}</div>
              <aside className="workspace-card" aria-label="Workspace access roles">
                <h3>Access roles</h3><p className="workspace-muted">Roles apply across the workspace, not only this project.</p>
                <dl className={styles.roles}><dt>Owner</dt><dd>Manages the workspace and ownership.</dd><dt>Admin</dt><dd>Manages team and project settings.</dd><dt>Developer</dt><dd>Manages integrations and API keys.</dd><dt>Contributor</dt><dd>Can test events.</dd><dt>Viewer</dt><dd>Read-only access.</dd></dl>
                <Link href={"/dashboard/workspaces/"+project.account_id+"/settings?tab=team"}>Workspace team settings →</Link>
              </aside>
            </div>
          </>
        )}
        {active === "usage" && (
          <>
            {usage?.data ? <ProjectUsage usage={usage.data}/> : <p role="alert">Usage is temporarily unavailable.</p>}
          </>
        )}
        {active === "recovery" && (recovery?.data ? <ProjectRecoverySettings projectId={projectId} initial={recovery.data} canManage={["owner","admin","developer"].includes(role ?? "")}/> : <p role="alert">Recovery settings are temporarily unavailable.</p>)}
        {active === "keys" && (
          <>
            {keys?.data ? <KeyManager projectId={projectId} initialKeys={keys.data.rows} activeLimit={keys.data.limit} observedAt={keys.data.observedAt} canEdit={keys.data.canEdit} canManage={["owner", "admin", "developer"].includes(role ?? "")} /> : <p role="alert">API keys could not be loaded.</p>}
          </>
        )}
      </section>
      {active === "general" && canDelete ? <DeleteProject id={project.id} name={project.name} /> : null}
    </div>
  );
}
