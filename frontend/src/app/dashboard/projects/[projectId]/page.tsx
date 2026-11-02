import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { ArrowLeft, CheckCircle2 } from "lucide-react";

import { KeyManager } from "@/components/key-manager";
import { docsApiBaseUrl } from "@/lib/docs-api-base";
import { DestinationManager } from "@/components/destination-manager";
import { docsApiBaseUrl } from "@/lib/docs-api-base";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { ApiKey, DeliveryEvent, Destination, PageResult, Project, Usage } from "@/lib/types";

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
  // Same recent-delivery panel as the Django production dashboard. Failure of
  // optional activity retrieval must not hide usable project credentials.
  const [activityResponse, destinationResponse, apiOrigin] = await Promise.all([
    djangoFetch(root + "events/?page=1", {}, token).catch(() => null),
    djangoFetch(root + "destinations/", {}, token).catch(() => null),
    docsApiBaseUrl(),
  ]);
  const activity: DeliveryEvent[] = activityResponse?.ok
    ? ((await activityResponse.json()) as PageResult<DeliveryEvent>).results.slice(0, 6)
    : [];
  const destinations: Destination[] = destinationResponse?.ok
    ? ((await destinationResponse.json()) as PageResult<Destination>).results
    : [];
  const canManageDestinations = ["owner", "admin", "developer"].includes(project.role ?? "");
  const sampleDestination = destinations.find(item => item.is_active);
  const integrationCode = sampleDestination ? [
    "curl -X POST '" + apiOrigin + "/api/v1/events/' \\",
    '  -H "Authorization: Bearer $HOOKSTRIDE_API_KEY" \\',
    '  -H "Content-Type: application/json" \\',
    '  -H "Idempotency-Key: booking-BK-1042-confirmed" \\',
    '  -d \'{"endpoint":"' + sampleDestination.id +
      '","event_type":"booking.confirmed","payload":{"booking_id":"BK-1042"}}\'',
  ].join("\n") : "";
  const destinationResponse = await djangoFetch(root + "destinations/", {}, token).catch(() => null);
  const destinations: Destination[] = destinationResponse?.ok
    ? ((await destinationResponse.json()) as PageResult<Destination>).results : [];
  const canManage = ["owner", "admin", "developer"].includes(project.role ?? "");
  const sample = destinations.find(item=>item.is_active);
  const baseUrl = await docsApiBaseUrl();
  const command = sample ? [
    "curl -X POST '" + baseUrl + "/api/v1/events/' \\\\",
    '  -H "Authorization: Bearer $API_KEY" \\\\',
    "  -H 'Content-Type: application/json' \\\\",
    "  -d '" + JSON.stringify({endpoint:sample.id,event_type:"booking.confirmed",payload:{booking_id:"BK-1042",status:"confirmed"}}) + "'",
  ].join("\\n") : "";
    const current = usage.current;
  const total = Number(current.events_ingested ?? 0);
  const delivered = Number(current.events_delivered ?? 0);
  const failed = Number(current.events_failed ?? 0);



  return <div>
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
      <div><span className="kicker">GET STARTED</span><h2>Three steps to your first webhook</h2></div>
      <span className="muted">Requires a receiving URL</span>
    </div>
    <p className="muted mt-3">Hookstride delivers signed events to another service&apos;s HTTP endpoint. Your destination is a receiving URL, not your website&apos;s homepage. <Link className="step-link" href="/how-it-works">What is Hookstride and why use it? →</Link></p>
    <div className="setup-grid">
      <Link className="setup-step" href={"/dashboard/projects/"+projectId+"/destinations"}><span className="step-index">01</span><span className="step-state">→ Start here</span><h3>Add a destination</h3><p>Enter a public URL that accepts signed HTTP POST requests.</p><span className="step-link">Add your URL ↗</span></Link>
      <a className="setup-step" href="#keys"><span className="step-index">02</span><span className="step-state">API access</span><h3>Get your API key</h3><p>Your application uses this key to send events.</p><span className="step-link">Manage keys ↗</span></a>
      <Link className="setup-step" href="/docs"><span className="step-index">03</span><span className="step-state">→ Try it</span><h3>Send your first event</h3><p>One request. We take care of delivery.</p><span className="step-link">See example ↗</span></Link>
    </div></section>
    <section id="destinations" className="setup-section">
      <div className="section-line">
        <div><span className="kicker">STEP 01</span><h2>Webhook destinations</h2>
          <p className="muted">Your application&apos;s receiving URLs.</p></div>
        <Link className="step-link" href={"/dashboard/projects/"+projectId+"/destinations"}>Delivery settings ↗</Link>
      </div>
      {destinationResponse?.ok
        ? <DestinationManager projectId={projectId} initial={destinations} canManage={canManageDestinations}/>
        : <p className="error" role="alert">Destinations could not be loaded. <Link href={"/dashboard/projects/"+projectId+"/destinations"}>Try again →</Link></p>}
    </section>
    <section className="integration-card" id="integration">
      <div className="integration-head">
        <div><span className="kicker">STEP 03</span><h2>Send your first event</h2>
          <p>Try a booking confirmation (<code>booking.confirmed</code>), then adapt the event type and payload to your application. Hookstride delivers the event; your receiver runs the business logic.</p>
        </div>
      </div>
      {integrationCode
        ? <><div className="example-window"><div className="code-topline">
            <span><i/><i/><i/> TERMINAL / CURL</span>
            <button type="button" className="copy-code" data-hs-copy="integration-code">Copy code</button>
          </div><pre id="integration-code"><code>{integrationCode}</code></pre></div>
          <p className="code-caption">Set <code>HOOKSTRIDE_API_KEY</code> in your backend environment. The destination ID is already included.</p></>
        : <div className="empty-code">Add an active destination and your example request will appear here.</div>}
    </section>
    <section className="dashboard-two-col" aria-label="Project integrations">
      <section id="destinations" className="content-card">
        <div className="card-head"><div><span className="kicker">STEP 01</span>
          <h2>Webhook destinations</h2><p>Your application's receiving URLs.</p></div>
          <span className="count">{destinations.length}</span>
        </div>
        <div className="item-list">
          {destinations.slice(0,6).map(destination=><div className="list-item destination-item" key={destination.id}>
            <span className="item-icon">↗</span>
            <div className="item-main"><strong>{destination.name}</strong>
              <span title={destination.url}>{destination.url}</span>
              <small>Destination ID: <code>{destination.id}</code></small></div>
            <span className={"state "+(destination.is_active ? "state-active" : "state-muted")}>{destination.is_active ? "Active" : "Paused"}</span>
          </div>)}
          {destinations.length===0&&<div className="empty-state">Your destinations will appear here.</div>}
        </div>
        <div className="workspace-actions dashboard-panel-actions">
          <Link className="workspace-button workspace-button-alt" href={"/dashboard/projects/"+projectId+"/destinations"}>{canManage ? "Manage destinations ↗" : "View destinations ↗"}</Link>
          {destinations.length>6 && <span className="workspace-muted">Showing 6 recent destinations</span>}
        </div>
      </section>
      <KeyManager projectId={projectId} initialKeys={keys} canManage={canManage}/>
    </section>
    <section className="integration-card" id="integration">
      <div className="integration-head"><div><span className="kicker">STEP 03</span><h2>Send your first event</h2>
        <p>Try a booking confirmation (<code>booking.confirmed</code>), then adapt the event type and payload to your own application. Hookstride delivers your event; your receiver handles the business logic.</p></div>
        <Link href="/docs#send-events" className="workspace-button workspace-button-alt">Integration guide ↗</Link>
      </div>
      {command ? <><div className="example-window"><div className="code-topline">
        <span><i/><i/><i/> TERMINAL / CURL</span>
        <button type="button" className="copy-code" data-copy="integration-code">Copy code</button>
      </div><pre id="integration-code"><code>{command}</code></pre></div>
      <p className="code-caption">Set <code>API_KEY</code> to a key created in step two. The destination ID is already included.</p>
      </> : <div className="empty-code">Add an active destination and your example request will appear here.</div>}
    </section>
    <section className="connections-section" id="connections">
      <div className="section-line"><div><span className="kicker">INBOUND GATEWAY</span>
        <h2>Connect a source. Route to your apps.</h2></div></div>
      <p className="connection-intro">Use a generated Hookstride URL to receive verified provider events and route them to your application. This is optional and separate from sending events with a Hookstride API key. <Link href="/docs#provider-credentials">Which keys go where? →</Link></p>
      <Link className="workspace-button workspace-button-alt" href={"/dashboard/projects/"+projectId+"/incoming"}>Manage incoming connections ↗</Link>
    </section>
    <section className="stats-row" aria-label="Delivery usage">
      <div><span>EVENTS THIS MONTH</span><strong>{total.toLocaleString()}</strong></div>
      <div><span>DELIVERED</span><strong>{delivered.toLocaleString()}</strong></div>
      <div><span>FAILED</span><strong>{failed.toLocaleString()}</strong></div>
      <div><span>MONTHLY ALLOWANCE</span><strong>{project.monthly_event_quota?.toLocaleString() ?? "Unlimited"}</strong></div>
    </section>
    <section id="activity" className="content-card activity-card">
      <div className="card-head">
        <div><span className="kicker">DELIVERY LOG</span><h2>Recent activity</h2>
          <p>See what happened to each event.</p></div>
        <Link className="step-link" href={"/dashboard/projects/"+projectId+"/events"}>View all activity ↗</Link>
      </div>
      <div className="activity-list">
        {activity.map(event=><Link className="activity-row"
          key={event.id} href={"/dashboard/projects/"+projectId+"/events/"+event.id}>
          <span className={"activity-status status-"+event.status}>{event.status}</span>
          <div className="activity-title"><strong>{event.event_type}</strong>
            <small>{event.id}</small></div>
          <span className="activity-date">{new Date(event.created_at).toLocaleString("en-GB", {
            day:"numeric", month:"short", hour:"2-digit", minute:"2-digit", timeZone:"UTC",
          })} UTC</span>
          <span className="activity-arrow" aria-hidden="true">↗</span>
        </Link>)}
        {activity.length===0&&<div className="empty-state">Your first event will appear here.</div>}
      </div>
    </section>
  </div>;
}
