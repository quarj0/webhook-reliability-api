import "server-only";
import { cache } from "react";
import { djangoFetch } from "@/lib/backend";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { parseRecoverySettings } from "@/lib/project-recovery";

export const readProjectRecovery = cache(async (projectId: string, token: string) => {
  const result = await boundedBackendRead(
    signal => djangoFetch("/control/v2/projects/" + projectId + "/recovery-settings/", { signal }, token),
    async response => parseRecoverySettings(await response.json()), 2000,
  );
  return result?.ok ? result.data ?? null : null;
});
