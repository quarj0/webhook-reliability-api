import Link from "next/link";
import { Suspense } from "react";

import { ActivityResults } from "@/components/activity-results";
import { destinationReachabilityCapabilities } from "@/lib/destination-reachability";
import { ActivityDestinationSetup } from "@/components/activity-destination-setup";
import "@/styles/delivery-inspector.css";
import { notFound, redirect } from "next/navigation";

import { parseEventPage } from "@/lib/activity-read";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { djangoFetch } from "@/lib/backend";
import { boundedInspectorJSON, destinationFilterOptions } from "@/lib/inspector-destination-filter";
import { sessionToken } from "@/lib/session";
import { inspectorFilterValueAllowed } from "@/lib/inspector-search";
import type {
  DeliveryEvent,
  Destination,
  PageResult,
  Project,
} from "@/lib/types";

export const metadata = { title: "Delivery logs" };

type FilterKey =
  | "q"
  | "status"
  | "event_type"
  | "idempotency_key"
  | "endpoint"
  | "origin"
  | "source_id"
  | "http_status"
  | "from_date"
  | "to_date";
type Query = Partial<Record<FilterKey | "page_size" | "page", string>>;
const filterKeys: FilterKey[] = [
  "q",
  "status",
  "event_type",
  "idempotency_key",
  "endpoint",
  "origin",
  "source_id",
  "http_status",
  "from_date",
  "to_date",
];
type IncomingSource = { id: string; name: string; provider: string };

export default async function EventsPage({
  params,
  searchParams,
}: {
  params: Promise<{ projectId: string }>;
  searchParams: Promise<Query>;
}) {
  const { projectId } = await params;
  const query = await searchParams;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");

  const page = /^[1-9]\d{0,3}$/.test(query.page ?? "") ? query.page! : "1";
  const filters = new URLSearchParams();
  for (const key of filterKeys) {
    const value = query[key];
    if (typeof value === "string" && inspectorFilterValueAllowed(key, value) && value) {
      filters.set(key, value);
    }
  }
  filters.set(
    "page_size",
    ["5", "10", "20", "50", "100"].includes(query.page_size ?? "")
      ? query.page_size!
      : "5",
  );
  const search = new URLSearchParams(filters);
  search.set("page", page);
  const base = "/control/v1/projects/" + projectId + "/";
  const baseLink = "/dashboard/projects/" + projectId + "/events";
  const optionalJSON = <T,>(path: string): Promise<T | null> =>
    boundedInspectorJSON<T>(signal => djangoFetch(base + path, { signal }, token));
  const projectRequest = boundedBackendRead<Project>(signal => djangoFetch(base, { signal }, token), r => r.json(), 5000);
  const destinations = optionalJSON<PageResult<Destination>>("destinations/");
  const sources = optionalJSON<{ sources: IncomingSource[] }>(
    "incoming/sources/",
  );
  const [projectResponse, eventResponse] = await Promise.all([
    projectRequest,
    boundedBackendRead(signal => djangoFetch(base + "events/?" + search.toString(), { signal }, token), async r => parseEventPage(await r.json()), 5000),
  ]);
  if (projectResponse?.status === 401 || eventResponse?.status === 401)
    redirect("/login");
  if (projectResponse?.status === 404) notFound();
  const project = projectResponse?.data ?? null;
  const events = eventResponse?.data ?? null;
  const invalid =
    eventResponse?.status === 400 || eventResponse?.status === 404;
  const forbidden =
    projectResponse?.status === 403 || eventResponse?.status === 403;
  if (!project || forbidden || invalid) {
    const retry = new URLSearchParams(search);
    return (
      <div className="workspace-main">
        <h1>Delivery logs</h1>
        <p role="alert" className="error">
          {forbidden
            ? "You don’t have access to this delivery history."
            : invalid
              ? "This page or filter is invalid. Return to the first page."
              : "Delivery history is temporarily unavailable."}
        </p>
        {invalid && !forbidden && (
          <Link href={baseLink} className="workspace-back">
            Clear filters
          </Link>
        )}
        {!invalid && !forbidden && (
          <form action={baseLink} method="get">
            {Array.from(retry, ([key, value]) => (
              <input key={key} type="hidden" name={key} value={value} />
            ))}
            <button type="submit" className="workspace-back">
              Retry delivery logs
            </button>
          </form>
        )}
      </div>
    );
  }
  const canExport = ["owner", "admin", "developer"].includes(
    project.role ?? "",
  );
  const reachability = destinationReachabilityCapabilities(project);

  return (
    <div className="workspace-main activity-explorer">
      <header className="workspace-heading">
        <div>
          <Link
            className="workspace-back"
            href={"/dashboard/projects/" + projectId}
          >
            ← Overview
          </Link>
          <p className="kicker">DELIVERY LOGS · {project.name}</p>
          <h1>Delivery inspector</h1>
          <p>Inspect signed deliveries, responses, and retries.</p>
        </div>
      </header>

      <Suspense
        fallback={
          <p className="workspace-muted" role="status">
            Loading delivery filters…
          </p>
        }
      >
        <DeliveryResultsSection
          projectId={projectId}
          events={Array.isArray(events?.results) ? events : null}
          filters={filters}
          search={search}
          page={Number(page)}
          canExport={canExport}
          canStartFirstWebhook={project.is_active && canExport}
          destinations={destinations}
          sources={sources}
        />
      </Suspense>
      {canExport && (
        <ActivityDestinationSetup
          projectId={projectId}
          reachabilityAvailable={reachability.available}
          reachabilityRequired={reachability.required}
          atomicContractAvailable={project.atomic_destination_contract === true}
          transformationsAvailable={project.workspace_plan_features?.included.payload_transformations !== false}
        />
      )}
    </div>
  );
}

async function DeliveryResultsSection({
  projectId,
  events,
  filters,
  search,
  page,
  canExport,
  canStartFirstWebhook,
  destinations: destinationRequest,
  sources: sourceRequest,
}: {
  projectId: string;
  events: PageResult<DeliveryEvent> | null;
  filters: URLSearchParams;
  search: URLSearchParams;
  page: number;
  canExport: boolean;
  canStartFirstWebhook: boolean;
  destinations: Promise<PageResult<Destination> | null>;
  sources: Promise<{ sources: IncomingSource[] } | null>;
}) {
  const [destinationResult, sourceResult] = await Promise.all([
    destinationRequest,
    sourceRequest,
  ]);
  const destinationOptions = destinationFilterOptions(destinationResult);
  const sources = Array.isArray(sourceResult?.sources)
    ? sourceResult.sources
    : undefined;
  return (
    <ActivityResults
      key={projectId + ":" + search.toString()}
      projectId={projectId}
      initialEvents={events}
      initialFilters={Object.fromEntries(filters.entries())}
      fields={[
        {
          key: "status",
          label: "Delivery status",
          options: ["pending", "delivering", "delivered", "failed"].map(
            (value) => ({ value, label: value }),
          ),
        },
        { key: "q", label: "Search event ID, destination/source ID, type or correlation key" },
        { key: "idempotency_key", label: "Exact idempotency key" },
        { key: "event_type", label: "Exact event type" },
        {
          key: "origin",
          label: "Origin",
          options: ["api", "incoming", "replay"].map((value) => ({
            value,
            label: value,
          })),
        },
        {
          key: "endpoint",
          label: "Destination",
          options: destinationOptions.options,
          allowDestinationID: true,
          optionHint: destinationOptions.hint,
        },
        {
          key: "source_id",
          label: "Incoming source",
          options: sources?.map((s) => ({ value: s.id, label: s.name })),
        },
        { key: "http_status", label: "HTTP status" },
        { key: "from_date", label: "From date (YYYY-MM-DD)" },
        { key: "to_date", label: "To date (YYYY-MM-DD)" },
      ]}
      initialPage={page}
      canExport={canExport}
      canStartFirstWebhook={canStartFirstWebhook}
    />
  );
}
