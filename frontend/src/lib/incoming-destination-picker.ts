import type { Destination, PageResult } from "@/lib/types";

// Do not choose a default from an incomplete first-page view.
export function singleDestination(page: PageResult<Destination>): Destination | undefined {
  if (page.count !== page.results.length) return undefined;
  const active = page.results.filter(row => row.is_active);
  return active.length === 1 ? active[0] : undefined;
}

// Retain at most one selected row outside the current page. Never retain
// a stale active selection if this page now identifies it as paused.
export function activePickerOptions(rows: Destination[], selected: Destination | undefined): Destination[] {
  const active = rows.filter(row => row.is_active);
  if (!selected?.is_active || rows.some(row => row.id === selected.id)) return active;
  return [selected, ...active];
}
