import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { TeamManager } from "@/components/team-manager";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { Project } from "@/lib/types";
import type { TeamResponse } from "@/lib/console-entities";

export default async function TeamPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = await params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const response = await djangoFetch("/control/v1/projects/" + projectId + "/", {}, token);
  if (response.status === 401) redirect("/login");
  if (response.status === 404) notFound();
  if (!response.ok) return <p role="alert" className="error">Workspace unavailable.</p>;
  const project = await response.json() as Project;
  if (!["owner", "admin"].includes(project.role ?? "")) {
    return <p role="alert" className="error">Only workspace owners and admins can manage members.</p>;
  }
  const team = await djangoFetch("/control/v1/workspaces/" + project.account_id + "/team/", {}, token);
  if (!team.ok) return <p role="alert" className="error">Team management unavailable.</p>;
  return <main><Link className="muted text-sm" href={"/dashboard/projects/"+projectId}>← {project.name}</Link>
    <h1 className="my-7 text-3xl font-bold">Workspace team</h1>
    <TeamManager initial={await team.json() as TeamResponse}/></main>;
}
