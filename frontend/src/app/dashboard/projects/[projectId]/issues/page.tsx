import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { isDeliveryID, parseEventPage } from "@/lib/activity-read";
import { djangoFetch } from "@/lib/backend";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { groupProjectIssues, issueWindowStart } from "@/lib/project-issues";
import { sessionToken } from "@/lib/session";
import type { Project } from "@/lib/types";
import styles from "./issues.module.css";

export const metadata = { title: "Issues" };
const sampleSize = 100;
const dateTime = new Intl.DateTimeFormat("en-GB", { dateStyle: "medium", timeStyle: "short", timeZone: "UTC" });

export default async function IssuesPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = await params;
  if (!isDeliveryID(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const backend = "/control/v1/projects/" + projectId + "/";
  const base = "/dashboard/projects/" + projectId;
  const now = new Date();
  const filter = new URLSearchParams({
    status: "failed",
    from_date: issueWindowStart(now),
    to_date: now.toISOString().slice(0, 10),
  });
  const fetchFilter = new URLSearchParams(filter);
  fetchFilter.set("page_size", String(sampleSize));
  const [projectResponse, failureResponse] = await Promise.all([
    boundedBackendRead<Project>(signal => djangoFetch(backend, { signal }, token), response => response.json()),
    boundedBackendRead(signal => djangoFetch(backend + "events/?" + fetchFilter, { signal }, token),
      async response => parseEventPage(await response.json())),
  ]);
  if (projectResponse?.status === 401 || failureResponse?.status === 401) redirect("/login");
  if (projectResponse?.status === 404) notFound();
  const forbidden = projectResponse?.status === 403 || failureResponse?.status === 403;
  const project = projectResponse?.data;
  const page = failureResponse?.data;
  const issues = typeof project?.id === "string" && project.id.toLowerCase() === projectId.toLowerCase() && typeof project.name === "string" && page &&
      !(page.count > 0 && page.results.length === 0) ? groupProjectIssues(page.results) : null;

  return (
    <div className="workspace-main">
      <header className="workspace-heading">
        <div>
          <p className="kicker">INSPECTOR</p>
          <h1>Issues</h1>
          <p>Find recurring delivery failures, identify the affected destination and inspect the latest failed event.</p>
        </div>
        {!forbidden && typeof project?.id === "string" && project.id.toLowerCase() === projectId.toLowerCase() && (
          <Link className="workspace-button workspace-button-alt" href={base + "/events?" + filter}>
            All failed deliveries
          </Link>
        )}
      </header>
      {forbidden ? <p role="alert">You don’t have access to this delivery history.</p> :
        !issues || !page ? (
          <section className="workspace-card">
            <p role="alert">Issues are temporarily unavailable.</p>
            <Link className="text-link" href={base + "/issues"}>Retry issues →</Link>
          </section>
        ) : issues.length === 0 ? (
          <section className="workspace-card">
            <h2>No issues in the last 7 days</h2>
            <p>No terminal delivery failures were found. Pending deliveries and retries are tracked in Delivery logs.</p>
            <Link className="text-link" href={base + "/events"}>Open delivery logs →</Link>
          </section>
        ) : (
          <section className="workspace-card" aria-labelledby="issue-groups-heading">
            <h2 id="issue-groups-heading">Delivery issues · last 7 days (UTC)</h2>
            <p className="workspace-muted">
              {page.count > page.results.length || page.next
                ? `Grouping the ${page.results.length} most recent of ${page.count} failed deliveries. Group counts are for this sample.`
                : `Grouping ${page.results.length} failed deliveries in this period.`}
            </p>
            <ul className={styles.list}>
              {issues.map(issue => {
                const destinationFilter = new URLSearchParams(filter);
                destinationFilter.set("endpoint", issue.endpoint);
                return (
                  <li key={issue.id} className={styles.issue}>
                    <div className={styles.description}>
                      <h3>{issue.destination || "Unnamed destination"}</h3>
                      <p>{issue.error.length > 240 ? issue.error.slice(0, 237) + "…" : issue.error}</p>
                      <small>{issue.occurrences} {issue.occurrences === 1 ? "delivery" : "deliveries"} · Last seen{" "}
                        <time dateTime={issue.latestAt}>{dateTime.format(new Date(issue.latestAt))} UTC</time></small>
                    </div>
                    <div className={styles.actions}>
                      <Link className="text-link" href={base + "/events/" + issue.id}>View failed event</Link>
                      <Link className="text-link" href={base + "/events?" + destinationFilter}>All destination failures</Link>
                    </div>
                  </li>
                );
              })}
            </ul>
          </section>
        )}
    </div>
  );
}
