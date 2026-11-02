import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { ArrowLeft, CheckCircle2 } from "lucide-react";

import { KeyManager } from "@/components/key-manager";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { ApiKey, Project, Usage } from "@/lib/types";

export default async function ProjectPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = await params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const root = "/control/v1/projects/" + projectId + "/";
  const responses = await Promise.all([
    djangoFetch(root, {}, token),
    djangoFetch(root + "usage/", {}, token),
    djangoFetch(root + "api-keys/", {}, token),
  ]);
  if (responses[0].status === 404) notFound();
  if (responses.some(r=>r.status===401)) redirect("/login");
  if (responses.some(r=>!r.ok)) {
    return <p role="alert" className="error">The project could not be loaded from the backend.</p>;
  }
  const [project, usage, keys] = await Promise.all([
    responses[0].json() as Promise<Project>,
    responses[1].json() as Promise<Usage>,
    responses[2].json() as Promise<ApiKey[]>,
  ]);

  return <main>
    <Link href="/dashboard" className="muted inline-flex items-center gap-2 text-sm"><ArrowLeft size={16}/> All projects</Link>
    <p className="mt-9 text-sm uppercase tracking-widest text-emerald-300">{project.account_name}</p>
    <h1 className="mt-3 text-4xl font-bold tracking-tight">{project.name}</h1>
    <p className="muted mt-3">{project.slug} · {project.role || "Member"}</p>
    <nav aria-label="Project sections" className="mt-6 flex flex-wrap gap-3">
      <Link className="btn secondary" href={"/dashboard/projects/"+projectId+"/destinations"}>Destinations</Link>
      <Link className="btn secondary" href={"/dashboard/projects/"+projectId+"/events"}>Delivery history</Link>
      <Link className="btn secondary" href={"/dashboard/projects/"+projectId+"/incoming"}>Incoming webhooks</Link>
      {["owner","admin"].includes(project.role??"") && <Link className="btn secondary" href={"/dashboard/projects/"+projectId+"/team"}>Team</Link>}
      {project.role==="owner" && <Link className="btn secondary" href={"/dashboard/projects/"+projectId+"/billing"}>Billing</Link>}
    </nav>
    <section className="grid-cards mt-10">
      <div className="panel p-6"><p className="muted text-sm">Monthly event quota</p><p className="stat mt-3">{project.monthly_event_quota?.toLocaleString() ?? "Usage-based"}</p></div>
      <div className="panel p-6"><p className="muted text-sm">Subscription</p><p className="stat mt-3">{project.subscription?.plan_code || "Free"}</p></div>
      <div className="panel p-6"><p className="muted text-sm">Status</p><p className="mt-3 flex items-center gap-2 text-xl font-bold"><CheckCircle2 size={19} className="text-emerald-300"/>{project.is_active?"Active":"Disabled"}</p></div>
    </section>
    <section className="panel mt-6 p-6"><h2 className="text-xl font-semibold">Usage</h2><p className="muted mt-2 text-sm">Event counts and billing records are maintained by the Django backend.</p><pre className="mt-4 overflow-x-auto rounded-lg bg-slate-950 p-4 text-xs">{JSON.stringify(usage.current,null,2)}</pre></section>
    <KeyManager projectId={projectId} initialKeys={keys}/>
  </main>;
}
