import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export const dynamic = "force-dynamic";

export async function GET(request: NextRequest) {
  const projectId = request.nextUrl.searchParams.get("project_id") || "";
  if (!/^[0-9a-f-]{36}$/i.test(projectId))
    return NextResponse.json({ detail: "Choose a project." }, { status: 400 });
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Sign in first." }, { status: 401 });
  try {
    const response = await djangoFetch(
      "/control/v1/support/project-actions/?project_id=" +
        encodeURIComponent(projectId),
      {},
      token,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Could not load project assistance." },
      {
        status: 503,
        headers: { "Cache-Control": "no-store" },
      },
    );
  }
}
