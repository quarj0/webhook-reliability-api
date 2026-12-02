import "server-only";

import { cache } from "react";

import { djangoFetch } from "@/lib/backend";
import { retryDashboardRead } from "@/lib/dashboard-read-retry";
import type { Project } from "@/lib/types";

export type DashboardMembership = {
  account_id: string;
  account_name: string;
  role: string;
  can_create_project?: boolean;
  project_allowance?: unknown;
};

type DashboardProfile = {
  email?: string;
  support_staff?: boolean;
  memberships?: DashboardMembership[];
};

async function read<T>(path: string, token: string) {
  const response = await retryDashboardRead((signal) => djangoFetch(path, { signal }, token));
  return {
    status: response.status,
    data: response.ok ? ((await response.json()) as T) : null,
  };
}

// React's request-local cache shares parsed payloads across the page and its
// layout. The key includes the session token and no response is persisted.
export const dashboardProfile = cache((token: string) =>
  read<DashboardProfile>("/control/v1/me/", token),
);

export const dashboardProjects = cache((token: string) =>
  read<Project[]>("/control/v1/projects/", token),
);
