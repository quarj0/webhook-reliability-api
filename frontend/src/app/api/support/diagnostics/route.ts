import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export async function GET(request: NextRequest) {
  const projectId = request.nextUrl.searchParams.get("project_id") ?? "";
  if (!/^[a-f0-9-]{36}$/i.test(projectId))
    return NextResponse.json({ detail: "Select a valid project." }, { status: 400 });
  const token = await sessionToken();
  if (!token) return NextResponse.json({ detail: "Sign in first." }, { status: 401 });
  try {
    const result = await djangoFetch(
      "/control/v1/support/diagnostics/?project_id=" + encodeURIComponent(projectId),
      {}, token,
    );
    return NextResponse.json(await readResponse(result), {
      status: result.status, headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json({ detail: "Diagnostics are unavailable." }, { status: 503 });
  }
}
