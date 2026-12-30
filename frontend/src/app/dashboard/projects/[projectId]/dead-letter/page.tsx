import Link from "next/link";
import {notFound,redirect} from "next/navigation";
import {sessionToken} from "@/lib/session";
import {boundedBackendRead} from "@/lib/bounded-backend-read";
import {fetchProjectDeadLetterQueue} from "@/lib/backend";
import {boundedDashboardJSON} from "@/lib/bounded-dashboard-json";
import {parseActionableQueue} from "@/lib/actionable-dead-letter-queue";

export const metadata={title:"Dead-letter queue"};

export default async function DeadLetterQueuePage({params,searchParams}:{
  params:Promise<{projectId:string}>,searchParams:Promise<Record<string,string|string[]|undefined>>
}){
  const {projectId}=await params;
  if(!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(projectId))notFound();
  const input=await searchParams;
  if(Object.keys(input).some(key=>key!=="page")||(input.page!==undefined&&(typeof input.page!=="string"||!(/^[1-9]\d{0,4}$/).test(input.page))))notFound();
  const page=Number(input.page??"1");
  if(page>40001)notFound();
  const token=await sessionToken();
  if(!token)redirect("/login");
  const base="/dashboard/projects/"+projectId;
  const path=base+"/dead-letter";
  const result=await boundedBackendRead(signal=>fetchProjectDeadLetterQueue(projectId,page,token,signal),
    async response=>parseActionableQueue(await boundedDashboardJSON(response,1024*1024),page),5000);
  if(result?.status===401)redirect("/login");
  const data=result?.ok?result.data:null;
  const href=(number:number)=>path+(number===1?"":"?page="+number);
  return <div className="workspace-main activity-explorer">
    <header className="workspace-heading"><div>
      <Link className="workspace-back" href={base+"/events"}>← Delivery logs</Link>
      <h1>Dead-letter queue</h1>
      <p>Unresolved failed HTTP deliveries. Successfully replayed ancestors no longer appear here; historical delivery logs remain unchanged.</p>
    </div><Link className="workspace-button workspace-button-alt" href={href(page)}>Refresh</Link></header>
    <section className="workspace-card" aria-label="Actionable dead-letter queue">
      {data ? <>
        <div className="workspace-card-head"><h2>Unresolved deliveries</h2><strong>{data.count.toLocaleString()}</strong></div>
        <p className="workspace-muted">Bulk replay is not available from this view. No events are replayed or charged by viewing this queue.</p>
        {data.results.length===0?<p role="status">No unresolved failed HTTP deliveries.</p>:
          <div className="workspace-scroll"><table className="workspace-table">
            <thead><tr><th>Event</th><th>Destination</th><th>Accepted (UTC)</th><th>Attempts</th><th>Last HTTP status</th></tr></thead>
            <tbody>{data.results.map(row=><tr key={row.id}>
              <td><Link href={base+"/events/"+row.id}>{row.event_type}</Link><br/><code>{row.id}</code></td>
              <td>{row.destination_name||"Destination not reported"}</td>
              <td>{new Date(row.created_at).toLocaleString("en-GB",{timeZone:"UTC"})}</td>
              <td>{row.attempt_count}</td><td>{row.last_http_status??"Not reported"}</td>
            </tr>)}</tbody>
          </table></div>}
        <nav aria-label="Dead-letter queue pages" className="workspace-actions">
          {data.hasPrevious&&<Link className="workspace-button workspace-button-alt" href={href(page-1)}>Previous</Link>}
          <span>Page {page}</span>
          {data.hasNext&&page<40001&&<Link className="workspace-button workspace-button-alt" href={href(page+1)}>Next</Link>}
        </nav>
      </>:<p role="alert">{result?.status===403?"You do not have access to this queue.":result?.status===404?"The project or requested queue page is unavailable.":"The actionable queue is temporarily unavailable. Historical failure counts are not used as a substitute."}</p>}
    </section>
  </div>;
}
