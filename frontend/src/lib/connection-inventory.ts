import type { IncomingBinding, IncomingRoute, IncomingSource } from "@/lib/console-entities";
import type { Destination } from "@/lib/types";

export const inventoryUuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

export function connectionInventory(
  sources: IncomingSource[], destinations: Destination[],
  routes: IncomingRoute[], bindings: IncomingBinding[],
) {
  const sourceMap = new Map(sources.map(source => [source.id, source]));
  const destinationMap = new Map(destinations.map(destination => [destination.id, destination]));
  type Entry = { source: IncomingSource; destinationId: string; routes: IncomingRoute[]; bindingCount: number };
  const pairs = new Map<string, Entry>();
  function pair(sourceId: string, destinationId: string, routing: "rules" | "reference") {
    const source = sourceMap.get(sourceId);
    if (!source || source.routing !== routing) return undefined;
    const key = sourceId + ":" + destinationId;
    const entry = pairs.get(key) ?? { source, destinationId, routes: [], bindingCount: 0 };
    pairs.set(key, entry);
    return entry;
  }
  for (const route of routes) pair(route.source, route.endpoint, "rules")?.routes.push(route);
  for (const binding of bindings) {
    const entry = pair(binding.source, binding.endpoint, "reference");
    if (entry) entry.bindingCount += 1;
  }
  return [...pairs.entries()].map(([id, entry]) => {
    const destination = destinationMap.get(entry.destinationId);
    const enabled = entry.source.is_active && (entry.bindingCount > 0 || entry.routes.some(route => route.is_active));
    const status = !enabled || destination?.is_active === false ? "Paused" : destination ? "Active" : "Status unavailable";
    const statusReasons = [
      ...(!entry.source.is_active ? ["Source paused"] : []),
      ...(entry.source.routing === "rules" && !entry.routes.some(route => route.is_active) ? ["All routing rules paused"] : []),
      ...(destination?.is_active === false ? ["Destination paused"] : []),
      ...(!destination ? ["Destination status unavailable"] : []),
    ];
    return { ...entry, id, destination, status, statusReasons };
  }).sort((a,b) => a.source.name.localeCompare(b.source.name) ||
    (a.destination?.name ?? a.destinationId).localeCompare(b.destination?.name ?? b.destinationId));
}

import { goIngressUrl } from "@/lib/incoming-route-capabilities";

import type { IncomingBinding, IncomingRoute, IncomingSource } from "@/lib/console-entities";
import type { Destination } from "@/lib/types";

export const inventoryUuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

export function connectionInventory(
  sources: IncomingSource[], destinations: Destination[],
  routes: IncomingRoute[], bindings: IncomingBinding[],
) {
  const sourceMap = new Map(sources.map(source => [source.id, source]));
  const destinationMap = new Map(destinations.map(destination => [destination.id, destination]));
  type Entry = { source: IncomingSource; destinationId: string; routes: IncomingRoute[]; bindingCount: number };
  const pairs = new Map<string, Entry>();
  function pair(sourceId: string, destinationId: string, routing: "rules" | "reference") {
    const source = sourceMap.get(sourceId);
    if (!source || source.routing !== routing) return undefined;
    const key = sourceId + ":" + destinationId;
    const entry = pairs.get(key) ?? { source, destinationId, routes: [], bindingCount: 0 };
    pairs.set(key, entry);
    return entry;
  }
  for (const route of routes) pair(route.source, route.endpoint, "rules")?.routes.push(route);
  for (const binding of bindings) {
    const entry = pair(binding.source, binding.endpoint, "reference");
    if (entry) entry.bindingCount += 1;
  }
  return [...pairs.entries()].map(([id, entry]) => {
    const destination = destinationMap.get(entry.destinationId);
    const enabled = entry.source.is_active && (entry.bindingCount > 0 || entry.routes.some(route => route.is_active));
    const status = !enabled || destination?.is_active === false ? "Paused" : destination ? "Active" : "Status unavailable";
    const statusReasons = [
      ...(!entry.source.is_active ? ["Source paused"] : []),
      ...(entry.source.routing === "rules" && !entry.routes.some(route => route.is_active) ? ["All routing rules paused"] : []),
      ...(destination?.is_active === false ? ["Destination paused"] : []),
      ...(!destination ? ["Destination status unavailable"] : []),
    ];
    return { ...entry, id, destination, status, statusReasons };
  }).sort((a,b) => a.source.name.localeCompare(b.source.name) ||
    (a.destination?.name ?? a.destinationId).localeCompare(b.destination?.name ?? b.destinationId));
}
export function inventoryWebhookUrl(source: IncomingSource): string | null {
  if (!inventoryUuid.test(source.id) || source.runtime !== "go" || !source.ingest_origin) return null;
  try {
    const origin = new URL(source.ingest_origin);
    if (origin.protocol !== "https:" || origin.username || origin.password || origin.search || origin.hash ||
      !["/", "/go", "/go/"].includes(origin.pathname)) return null;
    return goIngressUrl(source.ingest_origin, source.id) || null;
  } catch {
    return null;
  }
}
