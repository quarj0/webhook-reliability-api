import type { PeriodDays } from "./ops-types";

export const OPS_API_ROUTES = {
  overview: (days: PeriodDays) => `/api/overview?days=${days}`,
  delivery: "/internal/operator/delivery/",
  pauseDestination: (destId: string) =>
    `/internal/operator/delivery/destinations/${destId}/pause/`,
  workspaces: "/internal/operator/workspaces/",
  workspaceAction: (slug: string) =>
    `/internal/operator/workspaces/${slug}/actions/`,
  billing: "/internal/operator/billing/",
  refundAction: (ref: string) => `/internal/operator/billing/refunds/${ref}/`,
  support: "/internal/operator/support/",
  supportThread: (id: string) => `/internal/operator/support/${id}/`,
  supportReply: (id: string) => `/internal/operator/support/${id}/reply/`,
  incidents: "/internal/operator/incidents/",
  incidentUpdate: (id: string) => `/internal/operator/incidents/${id}/`,
  maintenance: "/internal/operator/maintenance/",
  auditLog: "/internal/operator/audit/",
} as const;

export async function opsFetchJson<T>(
  url: string,
  init?: RequestInit,
): Promise<T> {
  const res = await fetch(url, {
    ...init,
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    throw new Error(`Request failed (${res.status}) for ${url}`);
  }
  return (await res.json()) as T;
}
