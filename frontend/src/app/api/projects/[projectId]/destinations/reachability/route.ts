import { NextRequest, NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

export async function POST(
  request: NextRequest,
  { params }: { params: Promise<{ projectId: string }> },
) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const { projectId } = await params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId))
    return NextResponse.json({ detail: "Invalid project." }, { status: 400 });
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  const body = (await request.json().catch(() => null)) as {
    url?: unknown;
  } | null;
  if (typeof body?.url !== "string" || body.url.length > 500)
    return NextResponse.json(
      { detail: "Enter a public HTTPS URL." },
      { status: 400 },
    );
  try {
    const response = await djangoFetch(
      `/control/v1/projects/${projectId}/destinations/reachability/`,
      { method: "POST", body: JSON.stringify({ url: body.url }) },
      token,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Destination check is unavailable." },
      { status: 503 },
    );
  }
}
