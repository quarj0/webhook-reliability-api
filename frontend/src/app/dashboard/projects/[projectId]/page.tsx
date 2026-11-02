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
    <section className="console-hero">
      <div><span className="hero-eyebrow">YOUR WORKSPACE · {project.account_name}</span>
        <h1>{project.name}<span>.</span></h1>
        <p>{project.slug} · {project.role || "Member"} · Manage delivery, integrations and credentials.</p>
      </div>
      <div className="hero-side"><span className="pill"><i/> {project.is_active ? "Active project" : "Inactive project"}</span>
        <Link className="step-link" href="/dashboard">Switch project ↗</Link>
      </div>
    </section>
    <nav className="console-project-nav" aria-label="Project sections">
      <Link href={"/dashboard/projects/"+projectId+"/destinations"}>Destinations ↗</Link>
      <Link href={"/dashboard/projects/"+projectId+"/events"}>Activity ↗</Link>
      <Link href={"/dashboard/projects/"+projectId+"/incoming"}>Incoming webhooks ↗</Link>
      {["owner","admin"].includes(project.role??"") && <Link href={"/dashboard/projects/"+projectId+"/team"}>Team ↗</Link>}
      {project.role==="owner" && <Link href={"/dashboard/projects/"+projectId+"/billing"}>Billing ↗</Link>}
    </nav>
    <section className="setup-section"><div className="section-line">
      <div><span className="eyebrow">GET STARTED</span><h2>Three steps to your first webhook</h2></div>
      <span className="muted">Requires a receiving URL</span>
    </div>
    <p className="muted mt-3">Hookstride delivers signed events to another service&apos;s HTTP endpoint. Your destination is a receiving URL, not your website&apos;s homepage. <Link className="step-link" href="/how-it-works">What is Hookstride and why use it? →</Link></p>
    <div className="setup-grid">
      <Link className="setup-step" href={"/dashboard/projects/"+projectId+"/destinations"}><span className="step-index">01</span><span className="step-state">→ Start here</span><h3>Add a destination</h3><p>Enter a public URL that accepts signed HTTP POST requests.</p><span className="step-link">Add your URL ↗</span></Link>
      <a className="setup-step" href="#keys"><span className="step-index">02</span><span className="step-state">API access</span><h3>Get your API key</h3><p>Your application uses this key to send events.</p><span className="step-link">Manage keys ↗</span></a>
      <Link className="setup-step" href="/docs"><span className="step-index">03</span><span className="step-state">→ Try it</span><h3>Send your first event</h3><p>One request. We take care of delivery.</p><span className="step-link">See example ↗</span></Link>
    </div></section>
    <section className="console-subhead"><span className="eyebrow">PROJECT HEALTH</span><h2>Usage &amp; subscription</h2><p className="muted">Live values from this project, not other workspaces.</p></section>
    <div className="stats-row">
      <div><span>MONTHLY QUOTA</span><strong>{project.monthly_event_quota?.toLocaleString() ?? "Usage-based"}</strong></div>
      <div><span>SUBSCRIPTION</span><strong>{project.subscription?.plan_code || "Free"}</strong></div>
      <div><span>STATUS</span><strong>{project.is_active ? "Active" : "Disabled"}</strong></div>
      <div><span>API KEYS</span><strong>{keys.length}</strong></div>
    </div>
    <section className="content-card activity-card"><div className="card-head"><div><span className="eyebrow">CURRENT USAGE</span><h2>Event consumption</h2><p>Reported by the Django backend for this project.</p></div></div>
      <pre className="event-json">{JSON.stringify(usage.current,null,2)}</pre>
    </section>
    <div id="keys" className="setup-section"><div className="section-line"><div><span className="eyebrow">STEP 02</span><h2>API keys</h2></div></div>
      <KeyManager projectId={projectId} initialKeys={keys}/>
    </div>
    <div className="console-footer"><span>Hookstride</span><Link href="/docs">Need help? Browse the docs ↗</Link></div>
  </main>;
}
