import { NextRequest, NextResponse } from "next/server";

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
      "/control/v1/projects/" + projectId + "/alerts/",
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
  const requested = includedAlertLimit((data as { alerts_per_hour?: unknown }).alerts_per_hour, 5);
  if (requested === null) return reply({ detail: "Choose an integer from 1 to 5." }, 400);
  try {
    const response = await djangoFetch("/control/v1/projects/" + projectId + "/alerts/", {
      method: "PATCH", body: JSON.stringify({ alerts_per_hour: requested }),
      signal: AbortSignal.timeout(4000),
    }, token);
    if (!response.ok) return reply({ detail: "Limit not confirmed." },
      [400, 401, 403, 404, 405, 429].includes(response.status) ? response.status : 503);
    const state: unknown = await response.json();
    if (!alertLimitConfirmed(state, requested)) return reply({ detail: "Limit not confirmed." }, 503);
    return reply({ alerts_per_hour: requested, max_alerts_per_hour: 5 }, 200);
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
  const result = await boundedBackendRead<{ workspace_notification_budget?: unknown }>(
    signal => djangoFetch("/control/v1/projects/" + projectId + "/alerts/", { signal }, token),
    response => response.json(), 4000,
  );
  if (!result?.ok || !result.data) return reply({ detail: "Budget unavailable." },
    result && [401, 403, 404, 429].includes(result.status) ? result.status : 503);
  const raw = result.data.workspace_notification_budget;
  if (raw === null || raw === undefined) return reply({ workspace_notification_budget: null }, 200);
  const budget = parseWorkspaceNotificationBudget(raw);
  return budget ? reply({ workspace_notification_budget: budget }, 200) :
    reply({ detail: "Budget unavailable." }, 503);
}
