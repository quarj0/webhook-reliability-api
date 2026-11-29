import type { Destination, PageResult } from "@/lib/types";

export const DESTINATION_PAGE_SIZE = 50;

export function destinationPageNumber(raw: unknown): number {
  return typeof raw === "string" && /^[1-9]\d{0,4}$/.test(raw) ? Number(raw) : 1;
}

export function destinationPageCount(count: number): number {
  return Math.max(1, Math.ceil(count / DESTINATION_PAGE_SIZE));
}

export function parseDestinationPage(raw: unknown, page: number): PageResult<Destination> | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const data = raw as Record<string, unknown>;
  const count = data.count;
  if (typeof count !== "number" || !Number.isSafeInteger(count) || count < 0 ||
    !Number.isSafeInteger(page) || page < 1 || page > destinationPageCount(count) ||
    !Array.isArray(data.results) || data.results.length > DESTINATION_PAGE_SIZE ||
    data.results.length > count ||
    !(data.next === null || typeof data.next === "string") ||
    !(data.previous === null || typeof data.previous === "string")) return null;
  const results: Destination[] = [];
  const seen = new Set<string>();
  for (const row of data.results) {
    if (!row || typeof row !== "object" || Array.isArray(row) ||
      typeof row.id !== "string" || !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(row.id) ||
      seen.has(row.id) || typeof row.name !== "string" || typeof row.url !== "string" ||
      typeof row.is_active !== "boolean" || typeof row.created_at !== "string" ||
      typeof row.updated_at !== "string") return null;
    seen.add(row.id);
    results.push({ id: row.id, name: row.name, url: row.url, is_active: row.is_active,
      created_at: row.created_at, updated_at: row.updated_at });
  }
  // Ignore backend pagination URLs; only same-project page numbers generate links.
  return { count, next: page < destinationPageCount(count) ? String(page + 1) : null,
    previous: page > 1 ? String(page - 1) : null, results };
}

// A local deletion can collapse the last page while leaving its former
// first row absent from the current snapshot. Keep reconciliation accessible.
export function showDestinationNavigation(page: number, total: number, shown: number): boolean {
  return page > 1 || total > DESTINATION_PAGE_SIZE || shown < total;
}

export type DestinationCapacity = { active: number; limit: number };

export function parseDestinationCapacity(headers: Pick<Headers, "get">): DestinationCapacity | null {
  const active = headers.get("X-Hookstride-Active-Destination-Count");
  const limit = headers.get("X-Hookstride-Active-Destination-Limit");
  if (active === null || limit === null || !/^\d+$/.test(active) || !/^\d+$/.test(limit)) return null;
  const values = { active: Number(active), limit: Number(limit) };
  return Number.isSafeInteger(values.active) && Number.isSafeInteger(values.limit) ? values : null;
}
