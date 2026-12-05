import { NextRequest, NextResponse } from "next/server";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { parseRecentAlerts } from "@/lib/notification-activity";

export async function GET(_request: NextRequest, { params }: { params: Promise<{projectId: string}> }) {
  const reply = (body: unknown, status: number) => NextResponse.json(body, {status, headers: {"Cache-Control": "private, no-store"}});
  const { projectId } = await params;
  if (!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(projectId)) return reply({detail: "Invalid project."}, 404);
  const token = await sessionToken();
  if (!token) return reply({detail: "Not authenticated."}, 401);
  const response = await boundedBackendRead(
    signal => djangoFetch("/control/v1/projects/" + projectId + "/alerts/activity/recent/", {signal}, token),
    r => r.json(), 4000,
  );
  const snapshot = parseRecentAlerts(response?.data);
  if (!response?.ok || !snapshot) return reply({detail:"Recent activity unavailable."}, response && [401,403,404].includes(response.status) ? response.status : 503);
  return reply({ rows: snapshot }, 200);
}
