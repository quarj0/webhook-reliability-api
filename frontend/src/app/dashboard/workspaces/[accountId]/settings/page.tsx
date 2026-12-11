import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import { WorkspaceSettingsManager } from "@/components/workspace-settings-manager";
import { TeamManager } from "@/components/team-manager";
import type { TeamResponse } from "@/lib/console-entities";

export const metadata = {title:"Workspace settings"};

export default async function WorkspaceSettings({params,searchParams}:{params:Promise<{accountId:string}>;searchParams:Promise<{tab?:string;project?:string}>}) {
  const [{accountId},{tab,project}] = await Promise.all([params,searchParams]);
  if (!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(accountId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const root = "/control/v1/workspaces/"+accountId+"/";
  const response = await djangoFetch(root,{},token).catch(()=>null);
  if (response?.status === 401) redirect("/login");
  if (response?.status === 404) notFound();
  if (!response?.ok) return <p role="alert">Workspace settings are temporarily unavailable.</p>;
  const workspace = await response.json() as {id:string;name:string;role:string};
  const manageTeam = ["owner","admin"].includes(workspace.role);
  const active = manageTeam && tab === "team" ? "team" : "general";
  const team = active === "team" ? await djangoFetch(root+"team/",{},token).catch(()=>null) : null;
  const href = (section:string) => "/dashboard/workspaces/"+accountId+"/settings?tab="+section+(project?"&project="+encodeURIComponent(project):"");
  return <div className="workspace-main">
    <header className="workspace-heading"><div><h1>Workspace settings</h1><p>{workspace.name}</p></div></header>
    <nav className="workspace-actions" aria-label="Workspace settings tabs">
      <Link aria-current={active==="general"?"page":undefined} className="workspace-button workspace-button-alt" href={href("general")}>General</Link>
      {manageTeam && <Link aria-current={active==="team"?"page":undefined} className="workspace-button workspace-button-alt" href={href("team")}>Team</Link>}
    </nav>
    {active === "team" ? team?.ok ? <TeamManager initial={await team.json() as TeamResponse}/> : <p role="alert">Team management is unavailable.</p> : workspace.role === "owner" ? <WorkspaceSettingsManager key={workspace.name} id={workspace.id} name={workspace.name}/> : <section className="workspace-card"><h2>Organization</h2><p>{workspace.name}</p><p>Your role: {workspace.role}</p></section>}
  </div>;
}
