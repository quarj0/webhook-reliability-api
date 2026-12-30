import "server-only";

import { NextRequest, NextResponse } from "next/server";

import { djangoFetch } from "@/lib/backend";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { channelKind, parseChannels, parseChannelUpdate, type ChannelKind } from "@/lib/notification-channels";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
type Context = { params: Promise<{ projectId: string; kind: string }> };
const reply = (data: unknown, status: number) => NextResponse.json(data, {
  status, headers: { "Cache-Control": "private, no-store" },
});

export async function forwardChannel(
  request: NextRequest, projectId: string, method: "GET" | "PUT" | "PATCH", kind?: ChannelKind,
) {
  if (method !== "GET" && !validRequestOrigin(request)) return reply({ detail: "Invalid origin." }, 403);
  if (!uuid.test(projectId) || (method !== "GET" && !kind)) return reply({ detail: "Channel not found." }, 404);
  const token = await sessionToken();
  if (!token) return reply({ detail: "Not authenticated." }, 401);
  let input = null;
  if (method !== "GET" && kind) {
    try {
      const raw = await request.text();
      if (raw.length > 4096) return reply({ detail: "Invalid channel settings." }, 400);
      const body: unknown = JSON.parse(raw);
      input = parseChannelUpdate(kind, method, body);
    } catch { return reply({ detail: "Invalid channel settings." }, 400); }
    if (!input) return reply({ detail: "Invalid channel settings." }, 400);
  }
  const path = "/control/v2/projects/" + projectId + "/alerts/channels/" + (kind ? kind + "/" : "");
  const result = await boundedBackendRead(
    signal => djangoFetch(path, { method, signal, ...(input ? { body: JSON.stringify(input) } : {}) }, token),
    response => response.json(), method === "GET" ? 4000 : 6000,
  );
  const snapshot = parseChannels(result?.data);
  const row = snapshot?.channels.find(channel => channel.kind === kind);
  if (!result?.ok || !snapshot || (method === "PUT" && !row?.configured) ||
      (input && "enabled" in input && row?.enabled !== input.enabled) ||
      (input && "remove" in input && row?.configured !== false) ||
      (input && "failure" in input && (!row?.configured || row.failure !== input.failure ||
        row.recovery !== input.recovery))) {
    return reply({ detail: "Channel settings could not be confirmed." },
      result && [400, 401, 403, 404, 429].includes(result.status) ? result.status : 503);
  }
  return reply(snapshot, 200);
}

export async function forwardKind(request: NextRequest, context: Context, method: "PUT" | "PATCH") {
  const { projectId, kind } = await context.params;
  return forwardChannel(request, projectId, method, channelKind(kind) ?? undefined);
}
