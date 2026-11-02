import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { ArrowLeft } from "lucide-react";

import { ReplayButton } from "@/components/replay-button";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { DeliveryEventDetail, Project } from "@/lib/types";

export default async function EventDetailPage({ params }: {
  params: Promise<{ projectId: string; eventId: string }>;
}) {
  const { projectId, eventId } = await params;
  if (![projectId,eventId].every(id=>/^[a-f0-9-]{36}$/i.test(id))) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const [projectResponse,eventResponse] = await Promise.all([
    djangoFetch("/control/v1/projects/"+projectId+"/", {}, token),
    djangoFetch("/control/v1/projects/"+projectId+"/events/"+eventId+"/", {}, token),
  ]);
  if (projectResponse.status===404 || eventResponse.status===404) notFound();
  if (projectResponse.status===401 || eventResponse.status===401) redirect("/login");
  if (!projectResponse.ok || !eventResponse.ok) return <p role="alert" className="error">Could not load event details.</p>;
  const [project,event] = await Promise.all([
    projectResponse.json() as Promise<Project>,
    eventResponse.json() as Promise<DeliveryEventDetail>,
  ]);
  const canReplay = ["owner","admin","developer"].includes(project.role ?? "")
    && ["delivered","failed"].includes(event.status);
  return <main>
    <Link href={"/dashboard/projects/"+projectId+"/events"} className="muted inline-flex items-center gap-2 text-sm"><ArrowLeft size={16}/> Delivery history</Link>
    <div className="mt-8 flex flex-wrap items-center justify-between gap-4"><div><h1 className="text-3xl font-bold">{event.event_type}</h1><p className="muted mt-2 break-all text-sm">{event.id} · {event.status}</p></div>{canReplay&&<ReplayButton projectId={projectId} eventId={eventId}/>}</div>
    <div className="grid-cards my-8">{[["Destination",event.endpoint],["Attempts",event.attempt_count],["Last error",event.last_error||"None"]].map(([title,value])=><div className="panel p-5" key={String(title)}><p className="muted mb-2 text-sm">{title}</p><p className="break-all text-sm">{value}</p></div>)}</div>
    <section className="panel p-6"><h2 className="mb-3 text-lg font-bold">Event payload</h2><pre className="overflow-x-auto text-xs leading-6">{JSON.stringify(event.payload,null,2)}</pre></section>
    <section className="mt-8"><h2 className="mb-4 text-xl font-bold">Delivery attempts</h2>
      <div className="panel overflow-x-auto"><table className="table"><thead><tr><th>Attempt</th><th>HTTP</th><th>Duration</th><th>Result</th></tr></thead><tbody>
        {event.attempts.map(a=><tr key={a.attempt_number}><td>{a.attempt_number}</td><td>{a.status_code??"—"}</td><td>{a.duration_ms===null?"—":a.duration_ms+"ms"}</td><td className="max-w-md break-words text-sm">{a.error || a.response_body || "Success"}</td></tr>)}
        {event.attempts.length===0&&<tr><td className="muted" colSpan={4}>No attempts yet.</td></tr>}
      </tbody></table></div>
    </section>
  </main>;
}
