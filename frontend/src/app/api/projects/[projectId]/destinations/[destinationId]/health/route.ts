import { NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { destinationHealth } from "@/lib/destination-health";
import { sessionToken } from "@/lib/session";

const uuid = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i;
const headers = { "Cache-Control": "private, no-store" };
function unavailable(status: number) {
  return NextResponse.json({ detail: "Recovery health unavailable." }, { status, headers });
}

export async function GET(
  _request: Request,
  context: { params: Promise<{ projectId: string; destinationId: string }> },
) {
  const { projectId, destinationId } = await context.params;
  if (!uuid.test(projectId) || !uuid.test(destinationId)) return unavailable(400);
  const token = await sessionToken();
  if (!token) return unavailable(401);
  try {
    const response = await djangoFetch(
      `/control/v2/projects/${projectId}/destinations/${destinationId}/health/`,
      { signal: AbortSignal.timeout(5000) }, token,
    );
    if (response.status !== 200) {
      return unavailable([401, 403, 404, 429, 503].includes(response.status) ? response.status : 502);
    }
    const health = destinationHealth(await readResponse(response), projectId.toLowerCase(), destinationId.toLowerCase());
    return health ? NextResponse.json(health, { headers }) : unavailable(502);
  } catch {
    return unavailable(503);
  }
}
