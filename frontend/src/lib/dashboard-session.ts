import { alertLink } from "./alert-link";
import "server-only";

import { redirect } from "next/navigation";
import { billingSignInDestination } from "@/lib/dashboard-billing-return";
import { accountProfile } from "@/lib/account-profile";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

/** Enter the real dashboard only with a current backend-validated identity. */
export async function requireDashboardSession(destination?: string) {
  const returnPath = alertLink(destination) ? destination : billingSignInDestination(destination);
  const login = returnPath ? "/login?next=" + encodeURIComponent(returnPath) : "/login";
  const token = await sessionToken();
  if (!token) redirect(login);

  let profile = null;
  try {
    const response = await djangoFetch("/control/v2/me/", {
      signal: AbortSignal.timeout(5000),
    }, token);
    if (response.status === 200) {
      const result: unknown = await response.json();
      if (result && typeof result === "object" && !Array.isArray(result)) {
        profile = accountProfile((result as { user?: unknown }).user);
      }
    }
  } catch {
    // Missing, revoked, expired or unverified sessions cannot render a dashboard.
  }
  if (!profile) redirect(login);
  return profile;
}
