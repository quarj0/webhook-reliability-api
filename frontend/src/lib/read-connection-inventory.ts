import "server-only";
import { notFound, redirect } from "next/navigation";

import { djangoFetch } from "@/lib/backend";
import { parseDestinationPage } from "@/lib/destination-pages";
import { parseEventPage } from "@/lib/activity-read";
import { inventoryUuid } from "@/lib/connection-inventory";
import { sessionToken } from "@/lib/session";
import type { IncomingBinding, IncomingRoute, IncomingSource } from "@/lib/console-entities";
import type { Project } from "@/lib/types";

function records<T extends object>(raw: unknown, name: string, check: (item: Record<string, unknown>) => boolean): T[] | null {
  if (!raw || typeof raw !== "object") return null;
  const values = (raw as Record<string, unknown>)[name];
  if (!Array.isArray(values) || values.some(item => !item || typeof item !== "object" || Array.isArray(item) || !check(item))) return null;
  return values as T[];
}

function uuid(value: unknown): value is string {
  return typeof value === "string" && inventoryUuid.test(value);
}

export async function readConnectionInventory(projectId: string) {
  if (!uuid(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const base = "/control/v1/projects/" + projectId + "/";
  const options = { signal: AbortSignal.timeout(5000) };
  const responses = await Promise.all(
    ["", "incoming/sources/", "incoming/routes/", "incoming/bindings/", "destinations/"].map(
      route => djangoFetch(base + route, options, token).catch(() => null),
    ),
  );
  if (responses.some(response => response?.status === 401)) redirect("/login");
  if (responses[0]?.status === 404) notFound();
  if (responses.some(response => !response?.ok)) return null;
  const [project, sourcesRaw, routesRaw, bindingsRaw, destinationsRaw] = await Promise.all(
    responses.map(response => response?.json().catch(() => null)),
  );
  if (!project || typeof project.id !== "string" || project.id.toLowerCase() !== projectId.toLowerCase() || typeof project.name !== "string") return null;
  const sources = records<IncomingSource>(sourcesRaw, "sources", row =>
    uuid(row.id) && typeof row.name === "string" && typeof row.provider === "string" &&
    typeof row.routing === "string" && typeof row.is_active === "boolean" &&
    (row.ingest_origin === undefined || typeof row.ingest_origin === "string"));
  const routes = records<IncomingRoute>(routesRaw, "routes", row =>
    uuid(row.id) && uuid(row.source) && uuid(row.endpoint) && typeof row.event_pattern === "string" && typeof row.is_active === "boolean");
  const bindings = records<IncomingBinding>(bindingsRaw, "bindings", row => uuid(row.id) && uuid(row.source) && uuid(row.endpoint));
  const destinationPage = parseDestinationPage(destinationsRaw, 1);
  if (!sources || !routes || !bindings || !destinationPage) return null;
  return { project: project as Project, sources, routes, bindings, destinations: destinationPage.results, token };
}

export async function readRecentSourceDeliveries(projectId: string, sourceId: string, token: string) {
  if (!uuid(projectId) || !uuid(sourceId)) return null;
  const query = new URLSearchParams({ source_id: sourceId, origin: "incoming", page_size: "5" });
  try {
    const response = await djangoFetch("/control/v1/projects/" + projectId + "/events/?" + query,
      { signal: AbortSignal.timeout(5000) }, token);
    return response.ok ? parseEventPage(await response.json()) : null;
  } catch {
    return null;
  }
}
