import { NextRequest, NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export async function PUT(
  request: NextRequest,
  { params }: { params: Promise<{ projectId: string }> },
) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const { projectId } = await params;
  if (!uuid.test(projectId))
    return NextResponse.json({ detail: "Invalid project." }, { status: 404 });
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  let data: unknown;
  try {
    data = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid JSON." }, { status: 400 });
  }
  if (
    !data ||
    typeof data !== "object" ||
    Array.isArray(data) ||
    Object.keys(data).length !== 1 ||
    typeof (data as { enabled?: unknown }).enabled !== "boolean"
  )
    return NextResponse.json(
      { detail: "Provide an enabled boolean." },
      { status: 400 },
    );
  try {
    const response = await djangoFetch(
      "/control/v1/projects/" + projectId + "/alerts/",
      { method: "PUT", body: JSON.stringify(data) },
      token,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Alerts are temporarily unavailable." },
      { status: 503 },
    );
  }
}
