import { NextRequest, NextResponse } from "next/server";

import { alertIssueId, alertMuteId, parseMutedAlertPage } from "@/lib/alert-issue";
import { djangoFetch } from "@/lib/backend";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { sessionToken } from "@/lib/session";

type Context = { params: Promise<{ projectId: string }> };
const reply = (data: unknown, status: number) => NextResponse.json(data, {
  status, headers: { "Cache-Control": "private, no-store" },
});

export async function GET(request: NextRequest, context: Context) {
  const project = alertIssueId((await context.params).projectId);
  if (!project) return reply({ detail: "Project not found." }, 404);
  const token = await sessionToken();
  if (!token) return reply({ detail: "Not authenticated." }, 401);
  const values = request.nextUrl.searchParams.getAll("before");
  const before = alertMuteId(values[0]);
  if (values.length > 1 || (values.length === 1 && before === null)) return reply({ detail: "Invalid cursor." }, 400);
  const path = "/control/v1/projects/" + project + "/alerts/issues/mutes/" + (before === null ? "" : "?before=" + before);
  const result = await boundedBackendRead(
    signal => djangoFetch(path, { signal }, token), response => response.json(), 4000,
  );
  const snapshot = parseMutedAlertPage(result?.data, before);
  if (!result?.ok || !snapshot) return reply({ detail: "Muted issues are unavailable." },
    result && [401, 403, 404, 429].includes(result.status) ? result.status : 503);
  return reply(snapshot, 200);
}
