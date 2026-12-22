import { NextRequest, NextResponse } from "next/server";

import { legacyFailureEmailSnapshot, parseAlertEntitlements } from "@/lib/alert-rule-policy";
import { parseNotificationCredits } from "@/lib/notification-credits";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { includedAlertLimit, alertLimitConfirmed, parseWorkspaceNotificationBudget } from "@/lib/alert-allowance";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export async function PUT(
  request: NextRequest,
  { params }: { params: Promise<{ projectId: string }> },
) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const { projectId } = await params;
  if (!uuid.test(projectId))
    return NextResponse.json({ detail: "Invalid project." }, { status: 404 });
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  let data: unknown;
  try {
    data = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid JSON." }, { status: 400 });
  }
  if (
    !data ||
    typeof data !== "object" ||
    Array.isArray(data) ||
    Object.keys(data).length !== 1 ||
    typeof (data as { enabled?: unknown }).enabled !== "boolean"
  )
    return NextResponse.json(
      { detail: "Provide an enabled boolean." },
      { status: 400 },
    );
  try {
    const response = await djangoFetch(
      "/control/v2/projects/" + projectId + "/alerts/",
      { method: "PUT", body: JSON.stringify(data) },
      token,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Alerts are temporarily unavailable." },
      { status: 503 },
    );
  }
}

export async function PATCH(
  request: NextRequest,
  { params }: { params: Promise<{ projectId: string }> },
) {
  const reply = (data: unknown, status: number) => NextResponse.json(data, {
    status, headers: { "Cache-Control": "private, no-store" },
  });
  if (!validRequestOrigin(request)) return reply({ detail: "Invalid origin." }, 403);
  const { projectId } = await params;
  if (!uuid.test(projectId)) return reply({ detail: "Invalid project." }, 404);
  const token = await sessionToken();
  if (!token) return reply({ detail: "Not authenticated." }, 401);
  let data: unknown;
  try { data = await request.json(); } catch { return reply({ detail: "Invalid JSON." }, 400); }
  if (!data || typeof data !== "object" || Array.isArray(data) || Object.keys(data).length !== 1)
    return reply({ detail: "Provide only the hourly limit." }, 400);
  if (Object.hasOwn(data, "paid_alerts_enabled")) {
    const enabled = (data as { paid_alerts_enabled?: unknown }).paid_alerts_enabled;
    if (typeof enabled !== "boolean") return reply({ detail: "Use a boolean." }, 400);
    const result = await boundedBackendRead<{ paid_alerts_enabled?: unknown; notification_credits?: unknown }>(
      signal => djangoFetch("/control/v2/projects/" + projectId + "/alerts/", {
        method: "PATCH", body: JSON.stringify({ paid_alerts_enabled: enabled }), signal,
      }, token), response => response.json(), 4000,
    );
    const credits = parseNotificationCredits(result?.data?.notification_credits);
    if (!result?.ok || result.data?.paid_alerts_enabled !== enabled || !credits)
      return reply({ detail: "Paid preference not confirmed." }, 503);
    return reply({ paid_alerts_enabled: enabled, notification_credits: credits }, 200);
  }
  const requested = includedAlertLimit((data as { alerts_per_hour?: unknown }).alerts_per_hour, 5);
  if (requested === null) return reply({ detail: "Choose an integer from 1 to 5." }, 400);
  try {
    const response = await djangoFetch("/control/v2/projects/" + projectId + "/alerts/", {
      method: "PATCH", body: JSON.stringify({ alerts_per_hour: requested }),
      signal: AbortSignal.timeout(4000),
    }, token);
    if (!response.ok) return reply({ detail: "Limit not confirmed." },
      [400, 401, 403, 404, 405, 429].includes(response.status) ? response.status : 503);
    const state: unknown = await response.json();
    if (!alertLimitConfirmed(state, requested)) return reply({ detail: "Limit not confirmed." }, 503);
    return reply({ alerts_per_hour: requested, max_alerts_per_hour: (state as { max_alerts_per_hour: 1 | 5 }).max_alerts_per_hour }, 200);
  } catch {
    return reply({ detail: "Limit not confirmed." }, 503);
  }
}

export async function GET(
  _request: NextRequest,
  { params }: { params: Promise<{ projectId: string }> },
) {
  const reply = (data: unknown, status: number) => NextResponse.json(data, {
    status, headers: { "Cache-Control": "private, no-store" },
  });
  const { projectId } = await params;
  if (!uuid.test(projectId)) return reply({ detail: "Invalid project." }, 404);
  const token = await sessionToken();
  if (!token) return reply({ detail: "Not authenticated." }, 401);
  const result = await boundedBackendRead<{ workspace_notification_budget?: unknown; notification_credits?: unknown; paid_alerts_enabled?: unknown; enabled?: unknown; alert_entitlements?: unknown; alerts_per_hour?: unknown; max_alerts_per_hour?: unknown; recipient_email?: unknown; recipient_policy?: unknown; suppressed_last_24h?: unknown; pending_last_24h?: unknown }>(
    signal => djangoFetch("/control/v2/projects/" + projectId + "/alerts/", { signal }, token),
    response => response.json(), 4000,
  );
  if (!result?.ok || !result.data) return reply({ detail: "Budget unavailable." },
    result && [401, 403, 404, 429].includes(result.status) ? result.status : 503);
  const raw = result.data.workspace_notification_budget;
  const budget = raw == null ? null : parseWorkspaceNotificationBudget(raw);
  if (raw != null && !budget) return reply({ detail: "Budget unavailable." }, 503);
  const credits = parseNotificationCredits(result.data.notification_credits);
  const paid = result.data.paid_alerts_enabled;
  if (result.data.notification_credits !== undefined && (!credits || typeof paid !== "boolean"))
    return reply({ detail: "Notification credits unavailable." }, 503);
  const entitlement = parseAlertEntitlements(result.data.alert_entitlements);
  const cap = includedAlertLimit(result.data.alerts_per_hour, result.data.max_alerts_per_hour);
  const legacy = legacyFailureEmailSnapshot(result.data);
  const nonnegativeCount = (value: unknown): value is number =>
    typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
  return reply({
    workspace_notification_budget: budget,
    ...(typeof result.data.recipient_email==="string" && result.data.recipient_policy==="verified_workspace_owner_only" &&
      nonnegativeCount(result.data.suppressed_last_24h) && nonnegativeCount(result.data.pending_last_24h) ? {
        recipient_email: result.data.recipient_email, recipient_policy: result.data.recipient_policy,
        suppressed_last_24h: result.data.suppressed_last_24h, pending_last_24h: result.data.pending_last_24h,
      } : {}),
    ...(credits ? { notification_credits: credits, paid_alerts_enabled: paid } : {}),
    ...(entitlement && typeof result.data.enabled === "boolean" && cap !== null &&
      result.data.max_alerts_per_hour === entitlement.max_alerts_per_hour ? {
      enabled: result.data.enabled,
      alert_entitlements: entitlement,
      alerts_per_hour: cap,
      max_alerts_per_hour: entitlement.max_alerts_per_hour,
    } : legacy ? { enabled: result.data.enabled, max_alerts_per_hour: result.data.max_alerts_per_hour } : {}),
  }, 200);
}
