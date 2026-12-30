import { NextRequest, NextResponse } from "next/server";
import { fetchProjectAdvancedAnalytics } from "@/lib/backend";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { parseAdvancedAnalytics, isAnalyticsWindow } from "@/lib/advanced-analytics";
import { boundedDashboardJSON } from "@/lib/bounded-dashboard-json";
import { sessionToken } from "@/lib/session";

export async function GET(request: NextRequest, {params}: {params: Promise<{projectId:string}>}) {
  const reply = (data: unknown, status: number) => NextResponse.json(data, {
    status, headers: {"Cache-Control": "private, no-store"},
  });
  const {projectId} = await params;
  const query = request.nextUrl.searchParams;
  const window = query.get("window");
  if (!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(projectId) ||
      [...query.keys()].length !== 1 || !isAnalyticsWindow(window) ||
      !["1h","24h","7d","30d","90d"].includes(window)) return reply({detail:"Invalid analytics request."},400);
  const token = await sessionToken();
  if (!token) return reply({detail:"Not authenticated."},401);
  const result = await boundedBackendRead(
    signal => fetchProjectAdvancedAnalytics(projectId, window, token, AbortSignal.any([signal,request.signal])),
    async response => parseAdvancedAnalytics(await boundedDashboardJSON(response,4*1024*1024), projectId, window),
    25000,
  );
  if (!result?.ok || !result.data) {
    const status = result && [401,403,404,429].includes(result.status) ? result.status : 503;
    return reply({detail:"Analytics unavailable."},status);
  }
  return reply(result.data,200);
}
