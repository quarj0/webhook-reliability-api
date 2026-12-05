import { NextRequest, NextResponse } from "next/server";

import { alertIssueId, alertMuteId } from "@/lib/alert-issue";
import { djangoFetch } from "@/lib/backend";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { sessionToken, validRequestOrigin } from "@/lib/session";

type Context = { params: Promise<{ projectId: string; muteId: string }> };
const headers = { "Cache-Control": "private, no-store" };
const error = (detail: string, status: number) => NextResponse.json({ detail }, { status, headers });

export async function DELETE(request: NextRequest, context: Context) {
  if (!validRequestOrigin(request)) return error("Invalid origin.", 403);
  const { projectId, muteId } = await context.params;
  const project = alertIssueId(projectId);
  const id = alertMuteId(muteId);
  if (!project || id === null) return error("Muted issue not found.", 404);
  const token = await sessionToken();
  if (!token) return error("Not authenticated.", 401);
  const result = await boundedBackendRead(
    signal => djangoFetch("/control/v1/projects/" + project + "/alerts/issues/mutes/" + id + "/", {
      method: "DELETE", signal,
    }, token), async () => null, 4000,
  );
  if (result?.status === 204) return new NextResponse(null, { status: 204, headers });
  return error("Could not confirm that alerts resumed.",
    result && [401, 403, 404, 429].includes(result.status) ? result.status : 503);
}
