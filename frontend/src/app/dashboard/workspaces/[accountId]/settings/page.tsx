import { DashboardRouteTabs, dashboardWorkspaceTabs } from "@/components/dashboard-route-tabs";
import { notFound, redirect } from "next/navigation";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { dashboardProfile } from "@/lib/dashboard-data";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import { DashboardWorkspaceGrid } from "@/components/dashboard-workspace-grid";
import { DashboardWorkspaceInvite, DashboardWorkspaceProfile } from "@/components/dashboard-workspace-panels";
import { WorkspaceSettingsManager } from "@/components/workspace-settings-manager";
import { TeamManager } from "@/components/team-manager";
import type { TeamResponse } from "@/lib/console-entities";

export const metadata = {title:"Workspace settings"};

export default async function WorkspaceSettings({params,searchParams}:{params:Promise<{accountId:string}>;searchParams:Promise<{tab?:string;project?:string}>}) {
  const [{accountId},{tab,project}] = await Promise.all([params,searchParams]);
  if (!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(accountId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const root = "/control/v2/workspaces/"+accountId+"/";
  const response = await djangoFetch(root,{},token).catch(()=>null);
  if (response?.status === 401) redirect("/login");
  let workspace: {id:string;name:string;role:string};
  const lifecycleAvailable = response?.ok === true;
  if (response?.ok) {
    workspace = await response.json();
  } else if (response?.status === 404) {
    // A frontend-first deployment can precede the new lifecycle endpoint.
    // Fall back only to a verified current membership; mutations remain hidden.
    const profile = await dashboardProfile(token).catch(()=>null);
    if (profile?.status === 401) redirect("/login");
    if (!profile?.data || !Array.isArray(profile.data.memberships)) return <p role="alert">Workspace settings are temporarily unavailable.</p>;
    const member = profile.data.memberships.find(item => item.account_id.toLowerCase() === accountId.toLowerCase());
    if (!member) notFound();
    workspace = {id:member.account_id,name:member.account_name,role:member.role};
  } else return <p role="alert">Workspace settings are temporarily unavailable.</p>;
  const manageTeam = ["owner","admin"].includes(workspace.role);
  const active = tab === "team" ? "team" : "general";
  const team = manageTeam ? await boundedBackendRead<TeamResponse>(
    signal => djangoFetch(root+"team/", {signal}, token), result => result.json(),
  ) : null;
  if (team?.status === 401) redirect("/login");
  const roster = team?.ok && team.data?.account?.id?.toLowerCase() === accountId.toLowerCase() && team.data.role === workspace.role &&
    Array.isArray(team.data.members) && Array.isArray(team.data.invitations) ? team.data : null;
  const organization = workspace.role === "owner" && lifecycleAvailable
    ? <WorkspaceSettingsManager key={workspace.name} id={workspace.id} name={workspace.name}/>
    : <DashboardWorkspaceProfile name={workspace.name} details={[
        { caption: "Delivery Data Plane", value: "Unavailable" },
        { caption: "Tenant Isolation", value: "Workspace-scoped projects" },
        { caption: "Default Protection", value: "Managed per project" },
      ]} message={workspace.role === "owner"
        ? "Workspace editing and deletion are temporarily unavailable."
        : "Only the workspace owner can change the workspace name."}
      lifecycle={<p><button type="button" disabled>Delete workspace</button> · Unavailable</p>}
    />;
  const unavailable = <DashboardWorkspaceInvite unavailable={manageTeam
    ? "Team management is temporarily unavailable."
    : "Only workspace owners and admins can manage team invitations."} />;
  const href = (section:string) => "/dashboard/workspaces/"+accountId+"/settings?tab="+section+(project?"&project="+encodeURIComponent(project):"");
  return <div className="workspace-main">
    <header className="workspace-heading"><div><h1>Workspace settings</h1><p>{workspace.name}</p></div></header>
    <DashboardRouteTabs label="Workspace settings tabs" active={active} items={dashboardWorkspaceTabs
      .map(tab => ({ ...tab, href: href(tab.id) }))} />

    {roster
      ? <TeamManager key={accountId + ":" + active} initial={roster} organization={active === "general" ? organization : undefined} />
      : active === "team" ? unavailable : <DashboardWorkspaceGrid profile={organization} invitation={unavailable} />}


  </div>;
}
