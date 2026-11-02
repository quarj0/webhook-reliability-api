import Link from "next/link";
import { ArrowRight, Boxes, ShieldCheck } from "lucide-react";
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
  let memberships: { account_id: string; account_name: string; role: string }[] = [];
  try {
    const [response, profile] = await Promise.all([
      djangoFetch("/control/v1/projects/", {}, token),
      djangoFetch("/control/v1/me/", {}, token),
    ]);
    unauthorized = response.status === 401 || profile.status === 401;
    if (!response.ok || !profile.ok) loadError = true;
    else {
      projects = (await response.json()) as Project[];
      const data = await profile.json() as { memberships?: typeof memberships };
      memberships = data.memberships ?? [];
    }
  } catch { loadError = true; }
  if (unauthorized) redirect("/login");

  return <main>
    <div className="mb-9 flex flex-wrap items-end justify-between gap-4">
      <div><p className="mb-3 text-sm uppercase tracking-widest text-emerald-300">Developer console</p>
      <h1 className="text-4xl font-bold tracking-tight">Projects</h1>
      <p className="muted mt-3">Your webhook projects, quotas, and credentials in one place.</p></div>
      <span className="panel px-4 py-3 text-sm muted">{projects.length} projects</span>
    </div>
    {!loadError && <CreateProject workspaces={memberships.filter(
      member => ["owner","admin"].includes(member.role)
    )}/>}

    {loadError ? <p role="alert" className="error">Projects could not be loaded. The backend may be unavailable.</p> :
      projects.length === 0 ? <div className="panel p-10"><Boxes className="text-emerald-300" /><h2 className="mt-6 text-xl font-semibold">No accessible projects yet</h2><p className="muted mt-2">Create a workspace in the secure Django dashboard first.</p></div> :
      <div className="grid-cards">{projects.map(project=><Link href={"/dashboard/projects/"+project.id} key={project.id} className="panel block p-6 hover:border-emerald-400">
        <div className="flex items-center justify-between"><Boxes size={23} className="text-emerald-300"/><ArrowRight size={17} className="muted"/></div>
        <p className="muted mt-6 text-xs uppercase tracking-wider">{project.account_name}</p>
        <h2 className="mt-2 text-xl font-bold">{project.name}</h2>
        <div className="muted mt-5 flex gap-3 text-sm"><ShieldCheck size={16}/> {project.role || "Member"} · {project.subscription?.plan_code || "Free"}</div>
      </Link>)}</div>}
  </main>;
}
