import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { isDeliveryID, parseEventPage } from "@/lib/activity-read";
import { DashboardDlqTable } from "@/components/dashboard-dlq-table";
import { RotateCcw } from "lucide-react";
import { DashboardRecoverySummary, DashboardRecoveryBadge } from "@/components/dashboard-recovery-policy";
import { readProjectRecovery } from "@/lib/project-recovery-read";
import { IssueBulkReplay } from "@/components/issue-bulk-replay";
import { ReplayButton } from "@/components/replay-button";
import { djangoFetch } from "@/lib/backend";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { guidanceForDelivery } from "@/lib/delivery-diagnostics";
import { groupProjectIssues } from "@/lib/project-issues";
import { sessionToken } from "@/lib/session";
import type { Project } from "@/lib/types";
import styles from "./issues.module.css";

export const metadata = { title: "Issues" };
const sampleSize = 100;
const maxPages = 5;
const dateTime = new Intl.DateTimeFormat("en-GB", { dateStyle: "medium", timeStyle: "short", timeZone: "UTC" });
type Query = { days?: string; q?: string; sort?: string; endpoint?: string };

export default async function IssuesPage({ params, searchParams }: {
  params: Promise<{ projectId: string }>;
  searchParams: Promise<Query>;
}) {
  const [{ projectId }, query] = await Promise.all([params, searchParams]);
  if (!isDeliveryID(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const backend = "/control/v2/projects/" + projectId + "/";
  const base = "/dashboard/projects/" + projectId;
  const days = query.days === "1" ? 1 : query.days === "30" ? 30 : 7;
  const search = typeof query.q === "string" ? query.q.trim().slice(0, 160) : "";
  const sort = query.sort === "impact" ? "impact" : "recent";
  const endpoint = isDeliveryID(query.endpoint) ? query.endpoint : "";
  const now = new Date();
  const filter = new URLSearchParams({
    status: "failed",
    from_date: new Date(now.getTime() - (days - 1) * 86_400_000).toISOString().slice(0, 10),
    to_date: now.toISOString().slice(0, 10),
  });
  if (endpoint) filter.set("endpoint", endpoint);
  const fetchPage = (number: number) => {
    const fetchFilter = new URLSearchParams(filter);
    fetchFilter.set("page_size", String(sampleSize));
    fetchFilter.set("page", String(number));
    return boundedBackendRead(signal => djangoFetch(backend + "events/?" + fetchFilter, { signal }, token),
      async response => parseEventPage(await response.json()), 5000);
  };
  const [projectResponse, failureResponse] = await Promise.all([
    boundedBackendRead<Project>(signal => djangoFetch(backend, { signal }, token), response => response.json()),
    fetchPage(1),
  ]);
  if (projectResponse?.status === 401 || failureResponse?.status === 401) redirect("/login");
  if (projectResponse?.status === 404) notFound();
  const forbidden = projectResponse?.status === 403 || failureResponse?.status === 403;
  const project = projectResponse?.data;
  const page = failureResponse?.data;
  const authorized = !forbidden && typeof project?.id === "string" && project.id.toLowerCase() === projectId.toLowerCase() && typeof project.name === "string";
  const additional = authorized && page?.next ? await Promise.all(
    Array.from({length: Math.min(maxPages, Math.ceil(page.count / sampleSize)) - 1}, (_, i) => fetchPage(i + 2)),
  ) : [];
  if (additional.some(result => result?.status === 401)) redirect("/login");
  if (additional.some(result => result?.status === 403)) return <p role="alert">You don’t have access to this delivery history.</p>;
  const events = [...new Map([...(page?.results ?? []), ...additional.flatMap(result => result?.data?.results ?? [])].map(event => [event.id, event])).values()];
  const issues = authorized && page && !(page.count > 0 && page.results.length === 0) ? groupProjectIssues(events) : null;
  const partial = Boolean(page && (events.length < page.count || additional.some(result => !result?.data)));
  const destinations = new Set(issues?.map(issue => issue.endpoint));
  const visible = (issues ?? []).filter(issue => !search || (issue.destination + " " + issue.error).toLowerCase().includes(search.toLowerCase()));
  if (sort === "impact") visible.sort((a,b) => b.occurrences - a.occurrences || Date.parse(b.latestAt) - Date.parse(a.latestAt));
  const canReplay = ["owner","admin","developer"].includes(project?.role ?? "");
  const recovery = authorized ? await readProjectRecovery(projectId, token) : null;
  const capability = authorized && canReplay ? await boundedBackendRead<{included:boolean;available:boolean;max_batch:number}>(signal => djangoFetch(backend + "events/bulk-replay/", {signal}, token), result => result.json()) : null;
  const bulk = capability?.data;
  const bulkAvailable = bulk?.included === true && bulk.available === true && Number.isInteger(bulk.max_batch) && bulk.max_batch > 0 && bulk.max_batch <= 100;
  const bulkGroups = visible.map(issue=>({id:issue.id,destination:issue.destination || "Unnamed destination",error:issue.error,events:events.filter(event=>event.endpoint===issue.endpoint && (event.last_error.trim().replace(/\s+/g," ") || "No error details recorded")===issue.error).map(event=>({id:event.id,event_type:event.event_type}))}));
  const issueURL = base + "/issues";
  const issueEvents = events.filter(event => event.status === "failed" &&
    (!search || (event.destination_name + " " + event.last_error).toLowerCase().includes(search.toLowerCase())));
  const replayReason = bulk?.included === false ? "Unavailable on this plan" : "Unavailable";
  return (
    <div className="workspace-main">
      <header className="workspace-heading">
        <div>
          <p className="kicker">INSPECTOR</p>
          <h1>Issues</h1>
          <p>Investigate recurring failures, fix the receiver, then replay affected events.</p>
        </div>
        {authorized && <div className="workspace-actions">
          <Link className="workspace-button workspace-button-alt" href={base + "/events?" + filter}>All failed deliveries</Link>
          <Link className="workspace-button workspace-button-alt" href={issueURL + "?" + new URLSearchParams({days:String(days),q:search,sort,endpoint})}>Refresh</Link>
        </div>}
      </header>
      {forbidden ? <p role="alert">You don’t have access to this delivery history.</p> :
        !issues || !page ? <section className="workspace-card"><p role="alert">Issues are temporarily unavailable.</p><Link href={issueURL}>Retry issues →</Link></section> : <>
          <DashboardRecoverySummary state={recovery} count={issueEvents.length} action={<div className="hs-dlq-policy-actions">
            <Link className="hs-dlq-configure" href={base + "/destinations"}>Configure Policies</Link>
            {canReplay && bulkAvailable && issueEvents.length > 0
              ? <a className="hs-dlq-bulk" href="#issue-bulk-replay"><RotateCcw size={14} aria-hidden="true" /> Bulk Replay ({issueEvents.length})</a>
              : <button type="button" className="hs-dlq-bulk" title={!canReplay || !bulkAvailable ? replayReason : "No failed deliveries"} disabled>
                <RotateCcw size={14} aria-hidden="true" /> Bulk Replay ({issueEvents.length}){(!canReplay || !bulkAvailable) && <small>Unavailable</small>}
              </button>}
          </div>} />
          <DashboardDlqTable empty="No failed deliveries match this view." rows={issueEvents.map(event => ({
            id: event.id,
            state: <span className="hs-recovery-badge">Failed / DLQ</span>,
            event: <Link className="hs-dlq-event" href={base + "/events/" + event.id}><code>{event.id}</code><span>{event.event_type}</span></Link>,
            destination: <><div>{event.destination_name || "Unnamed destination"}</div><DashboardRecoveryBadge state={recovery} destinationId={event.endpoint} /></>,
            failure: event.last_error || "No error details recorded",
            recovery: canReplay ? <ReplayButton projectId={projectId} eventId={event.id} label="Replay Now" className="hs-dlq-configure" />
              : <button type="button" className="hs-dlq-configure" disabled title="Unavailable for your role">Replay Now · Unavailable</button>,
          }))} />
          <div className={styles.summary}>
            <section className="workspace-card"><span>Failed deliveries</span><strong>{page.count.toLocaleString()}</strong></section>
            <section className="workspace-card"><span>Failure groups{partial ? " (sample)" : ""}</span><strong>{issues.length.toLocaleString()}</strong></section>
            <section className="workspace-card"><span>Affected destinations{partial ? " (sample)" : ""}</span><strong>{destinations.size.toLocaleString()}</strong></section>
          </div>
          <section className="workspace-card" aria-labelledby="issue-groups-heading">
            <h2 id="issue-groups-heading">Delivery issues</h2>
            <form action={issueURL} method="get" className={styles.filters}>
              <label className="workspace-field">Period<select name="days" defaultValue={String(days)}><option value="1">Today (UTC)</option><option value="7">Last 7 days</option><option value="30">Last 30 days</option></select></label>
              <label className="workspace-field">Search failures<input name="q" defaultValue={search} maxLength={160} placeholder="Destination or error"/></label>
              <label className="workspace-field">Sort by<select name="sort" defaultValue={sort}><option value="recent">Most recent</option><option value="impact">Most failed deliveries</option></select></label>
              {endpoint && <input type="hidden" name="endpoint" value={endpoint}/>}
              <button className="workspace-button">Apply filters</button>
              <Link href={issueURL}>Clear</Link>
            </form>
            <p className="workspace-muted">
              {partial ? `Grouping ${events.length} recent failed deliveries out of ${page.count}. Counts and search results reflect the available sample (up to 500).` : `Grouping ${events.length} failed deliveries in this period.`}
              {" "}Historical failures remain visible after a successful replay; this is not a live incident-resolution tracker.
            </p>
            {endpoint && <p>Filtered by destination. <Link href={issueURL}>Show all destinations</Link></p>}
            {canReplay && visible.length > 0 && (bulkAvailable && bulk ? <div id="issue-bulk-replay"><IssueBulkReplay key={issueURL+"?"+new URLSearchParams({days:String(days),q:search,sort,endpoint})} projectId={projectId} groups={bulkGroups} limit={bulk.max_batch}/></div> : bulk?.included === false ? <p className="workspace-muted">Bulk replay is included with Flex and Team. Individual replay remains available.</p> : <p className="workspace-muted">Bulk replay is temporarily unavailable.</p>)}
            {visible.length === 0 ? <div className="empty-state"><h3>{issues.length ? "No matching issues" : "No issues in this period"}</h3><p>{issues.length ? "Try a different search." : "No terminal delivery failures were found. Pending deliveries and retries are tracked in Delivery logs."}</p></div> : <ul className={styles.list}>
              {visible.map(issue => {
                const destinationFilter = new URLSearchParams(filter);
                destinationFilter.set("endpoint", issue.endpoint);
                const groupEvents = events.filter(event => event.endpoint === issue.endpoint && (event.last_error.trim().replace(/\s+/g, " ") || "No error details recorded") === issue.error).sort((a,b)=>Date.parse(b.created_at)-Date.parse(a.created_at));
                const first = groupEvents.at(-1)?.created_at ?? issue.latestAt;
                const statusMatch = /\bHTTP\s+(?:status\s+)?([345]\d{2})\b/i.exec(issue.error);
                const guidance = guidanceForDelivery("failed", statusMatch ? Number(statusMatch[1]) : null, false);
                return <li key={issue.id} className={styles.issue}>
                  <div className={styles.description}>
                    <h3>{issue.destination || "Unnamed destination"}</h3>
                    <DashboardRecoveryBadge state={recovery} destinationId={issue.endpoint} />
                    <p>{issue.error}</p>
                    <small>{issue.occurrences} failed {issue.occurrences === 1 ? "delivery" : "deliveries"} · First in sample {dateTime.format(new Date(first))} UTC · Latest {dateTime.format(new Date(issue.latestAt))} UTC</small>
                    <details className={styles.detail}>
                      <summary>Investigate {issue.occurrences} affected {issue.occurrences === 1 ? "event" : "events"}</summary>
                      <p><strong>{guidance.title}</strong> — {guidance.detail}</p>
                      <div className={styles.eventRows}>{groupEvents.slice(0, 5).map(event => <div key={event.id} className={styles.eventRow}><div><Link href={base + "/events/" + event.id}>{event.event_type}</Link><small>{dateTime.format(new Date(event.created_at))} UTC · {event.attempt_count} attempts</small></div>{canReplay && !bulkAvailable && <ReplayButton projectId={projectId} eventId={event.id}/>}</div>)}</div>
                      {groupEvents.length>5&&<Link href={base+"/events?"+destinationFilter}>View all matching deliveries →</Link>}
                      {bulkAvailable&&<p className="workspace-muted">Select deliveries in Bulk replay above.</p>}
                    </details>
                  </div>
                  <div className={styles.actions}>
                    <Link className="text-link" href={base + "/events/" + issue.id}>Inspect latest</Link>
                    <Link className="text-link" href={base + "/events?" + destinationFilter}>Destination failures</Link>
                    <Link className="text-link" href={issueURL + "?" + new URLSearchParams({days:String(days),endpoint:issue.endpoint,sort})}>Filter destination</Link>
                  </div>
                </li>;
              })}
            </ul>}
          </section>
        </>}
    </div>
  );
}
