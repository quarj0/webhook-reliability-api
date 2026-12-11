import { NextRequest, NextResponse } from "next/server";

import { djangoFetch } from "@/lib/backend";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { destinationReplayId, parseAutoReplayPatch, parseDestinationAutoReplay } from "@/lib/destination-auto-replay";
import { sessionToken, validRequestOrigin } from "@/lib/session";

type Context = { params: Promise<{ projectId: string; destinationId: string }> };
const reply = (body: unknown, status: number) =>
  NextResponse.json(body, { status, headers: { "Cache-Control": "private, no-store" } });

async function forward(request: NextRequest, context: Context, write: boolean) {
  if (write && !validRequestOrigin(request)) return reply({ detail: "Invalid origin." }, 403);
  const { projectId, destinationId } = await context.params;
  if (!destinationReplayId(projectId) || !destinationReplayId(destinationId))
    return reply({ detail: "Destination not found." }, 404);
  const token = await sessionToken();
  if (!token) return reply({ detail: "Not authenticated." }, 401);
  let patch = null;
  if (write) {
    try {
      const raw = await request.text();
      if (raw.length > 128) return reply({ detail: "Invalid preference." }, 400);
      patch = parseAutoReplayPatch(JSON.parse(raw));
    } catch { return reply({ detail: "Invalid preference." }, 400); }
    if (!patch) return reply({ detail: "Provide only the automatic replay preference." }, 400);
  }
  const path = "/control/v1/projects/" + projectId + "/destinations/" + destinationId + "/";
  const result = await boundedBackendRead(
    signal => djangoFetch(path, { signal, ...(patch ? { method: "PATCH", body: JSON.stringify(patch) } : {}) }, token),
    response => response.json(), 4500,
  );
  const snapshot = parseDestinationAutoReplay(result?.data, destinationId);
  if (!result?.ok || !snapshot || (patch && (snapshot.auto_replay_enabled !== patch.auto_replay_enabled ||
        (patch.auto_replay_enabled && !snapshot.auto_replay_available)))) {
    return reply({ detail: "Automatic replay could not be confirmed." },
      result && [400, 401, 403, 404, 409, 429].includes(result.status) ? result.status : 503);
  }
  return reply(snapshot, 200);
}

export function GET(request: NextRequest, context: Context) { return forward(request, context, false); }
export function PATCH(request: NextRequest, context: Context) { return forward(request, context, true); }
