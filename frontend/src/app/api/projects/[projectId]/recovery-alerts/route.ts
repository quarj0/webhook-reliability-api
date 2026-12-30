import { NextRequest, NextResponse } from "next/server";

import { djangoFetch } from "@/lib/backend";
import { parseRecoveryAlerts } from "@/lib/recovery-alerts";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
function reply(data: unknown, status: number) {
  return NextResponse.json(data, { status, headers: { "Cache-Control": "private, no-store" } });
}

export async function PUT(
  request: NextRequest,
  { params }: { params: Promise<{ projectId: string }> },
) {
  if (!validRequestOrigin(request)) return reply({ detail: "Invalid origin." }, 403);
  const { projectId } = await params;
  if (!uuid.test(projectId)) return reply({ detail: "Invalid project." }, 404);
  const token = await sessionToken();
  if (!token) return reply({ detail: "Not authenticated." }, 401);
  let data: unknown;
  try { data = await request.json(); } catch { return reply({ detail: "Invalid JSON." }, 400); }
  if (!data || typeof data !== "object" || Array.isArray(data) ||
    Object.keys(data).length !== 1 || typeof (data as { enabled?: unknown }).enabled !== "boolean") {
    return reply({ detail: "Provide an enabled boolean." }, 400);
  }
  const { enabled } = data as { enabled: boolean };
  try {
    const response = await djangoFetch(
      "/control/v2/projects/" + projectId + "/recovery-alerts/",
      { method: "PUT", body: JSON.stringify({ enabled }), signal: AbortSignal.timeout(5000) }, token,
    );
    if (!response.ok) {
      const status = [400, 401, 403, 404, 429].includes(response.status) ? response.status : 503;
      return reply({ detail: "Recovery alert preference could not be confirmed." }, status);
    }
    const state = parseRecoveryAlerts(await response.json());
    if (!state || state.enabled !== enabled) return reply({ detail: "Preference unconfirmed." }, 503);
    return reply(state, 200);
  } catch {
    return reply({ detail: "Recovery alerts are temporarily unavailable." }, 503);
  }
}

export async function GET(_request:NextRequest,{params}:{params:Promise<{projectId:string}>}) {
  const {projectId}=await params;
  if (!uuid.test(projectId)) return reply({detail:"Invalid project."},404);
  const token=await sessionToken();
  if (!token) return reply({detail:"Not authenticated."},401);
  try {
    const upstream=await djangoFetch("/control/v2/projects/"+projectId+"/recovery-alerts/",{
      signal:AbortSignal.timeout(5000),
    },token);
    if (!upstream.ok) return reply({detail:"Recovery alerts unavailable."},
      [401,403,404,429].includes(upstream.status)?upstream.status:503);
    const data=parseRecoveryAlerts(await upstream.json());
    return data ? reply(data,200) : reply({detail:"Recovery alerts unavailable."},503);
  } catch { return reply({detail:"Recovery alerts unavailable."},503); }
}
