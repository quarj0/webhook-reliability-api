import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { ArrowLeft } from "lucide-react";

import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { DeliveryEvent, DeliveryStats, PageResult, Project } from "@/lib/types";

export default async function EventsPage({ params, searchParams }: {
  params: Promise<{ projectId: string }>;
  searchParams: Promise<{ status?: string; page?: string }>;
}) {
  const { projectId } = await params;
  const query = await searchParams;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const status = ["pending", "delivering", "delivered", "failed"].includes(query.status ?? "") ? query.status! : "";
  const page = /^[1-9]\d{0,3}$/.test(query.page ?? "") ? query.page! : "1";
  const base = "/control/v1/projects/" + projectId + "/";
  const search = new URLSearchParams({ page });
  if (status) search.set("status", status);
  const responses = await Promise.all([
    djangoFetch(base, {}, token),
    djangoFetch(base + "events/?" + search.toString(), {}, token),
    djangoFetch(base + "delivery-stats/", {}, token),
  ]);
  if (responses.some(x=>x.status===401)) redirect("/login");
  if (responses[0].status===404) notFound();
  if (responses.some(x=>!x.ok)) return <p role="alert" className="error">Could not load event history.</p>;
  const [project, events, stats] = await Promise.all([
    responses[0].json() as Promise<Project>,
    responses[1].json() as Promise<PageResult<DeliveryEvent>>,
    responses[2].json() as Promise<DeliveryStats>,
  ]);
  const baseLink = "/dashboard/projects/" + projectId + "/events";
  return <main>
    <Link href={"/dashboard/projects/" + projectId} className="muted inline-flex items-center gap-2 text-sm"><ArrowLeft size={16}/> {project.name}</Link>
    <h1 className="mt-8 text-3xl font-bold">Webhook delivery history</h1>
    <p className="muted mt-3">Project-isolated events and delivery attempts.</p>
    <div className="grid-cards my-8">
      {([["Total",stats.events.total],["Delivered",stats.events.delivered],["Failed",stats.events.failed],["Pending",stats.events.pending]] as const).map(([label,value])=><div className="panel p-5" key={label}><p className="muted text-sm">{label}</p><strong className="stat mt-2 block">{value}</strong></div>)}
    </div>
    <nav className="mb-4 flex flex-wrap gap-4 text-sm" aria-label="Filter delivery status">
      {["","pending","delivering","delivered","failed"].map(value=><Link key={value} className={status === value ? "font-bold text-emerald-300" : "muted"} href={baseLink + (value ? "?status=" + value : "")}>{value || "All"}</Link>)}
    </nav>
    <div className="panel overflow-x-auto"><table className="table"><thead><tr><th>Event</th><th>Status</th><th>Attempts</th><th>Created</th></tr></thead><tbody>
      {events.results.map(event=><tr key={event.id}>
        <td><Link href={baseLink + "/" + event.id} className="font-semibold">{event.event_type}</Link><br/><code className="muted text-xs">{event.id}</code></td>
        <td className={event.status === "delivered" ? "text-emerald-300" : event.status === "failed" ? "text-rose-300" : "text-amber-300"}>{event.status}</td>
        <td>{event.attempt_count}</td>
        <td className="text-sm muted">{new Date(event.created_at).toLocaleString("en-GB", { timeZone: "UTC" })} UTC</td>
      </tr>)}
      {events.results.length===0&&<tr><td colSpan={4} className="muted">No events match this filter.</td></tr>}
    </tbody></table></div>
    <nav className="mt-5 flex justify-between text-sm" aria-label="Event pages">
      {Number(page)>1 ? <Link className="btn secondary" href={baseLink+"?"+new URLSearchParams({ ...(status ? { status } : {}), page:String(Number(page)-1) })}>Previous</Link>:<span/>}
      <span className="muted self-center">Page {page} · {events.count} events</span>
      {events.next ? <Link className="btn secondary" href={baseLink+"?"+new URLSearchParams({ ...(status ? { status } : {}), page:String(Number(page)+1) })}>Next</Link>:<span/>}
    </nav>
  </main>;
}
