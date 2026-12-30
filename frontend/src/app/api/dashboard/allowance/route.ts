import { NextRequest, NextResponse } from "next/server";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import { parseWorkspaceAllowance } from "@/lib/workspace-allowance";

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const headers = { "Cache-Control": "private, no-store" };
const reply = (data: unknown, status = 200) => NextResponse.json(data, { status, headers });

export async function GET(request: NextRequest) {
  const token = await sessionToken();
  if (!token) return reply({ detail: "Session expired." }, 401);
  const query = request.nextUrl.searchParams;
  const project = query.get("project") ?? "";
  const workspace = query.get("workspace") ?? "";
  if (query.size !== 2 || query.getAll("project").length !== 1 ||
      query.getAll("workspace").length !== 1 || !uuid.test(project) || !uuid.test(workspace))
    return reply({ detail: "Invalid workspace allowance scope." }, 400);
  try {
    // This dedicated route is itself environment- and membership-qualified
    // by the backend. Do not fetch an entire project inventory every 5s.
    const response = await djangoFetch(
      "/control/v2/projects/" + project + "/allowance/",
      { signal: AbortSignal.any([request.signal, AbortSignal.timeout(5000)]) }, token,
    );
    if (!response.ok) {
      const status = [401, 403, 404, 410, 429].includes(response.status) ? response.status : 503;
      return reply({ detail: "Workspace allowance unavailable." }, status);
    }
    const data = await response.json();
    const allowance = parseWorkspaceAllowance(data?.allowance);
    if (data?.project !== project || data?.workspace !== workspace || data?.environment !== "production" ||
        allowance?.workspace_allowance_observation_version !== 1 ||
        typeof allowance.workspace_allowance_live !== "boolean" ||
        typeof allowance.workspace_allowance_observation_basis !== "string")
      return reply({ detail: "Workspace allowance scope unavailable." }, 503);
    return reply({ project, workspace, environment: "production", allowance });
  } catch { return reply({ detail: "Workspace allowance unavailable." }, 503); }
}
