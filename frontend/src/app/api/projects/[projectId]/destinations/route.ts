import { NextRequest, NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ projectId: string }> },
) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const { projectId } = await context.params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId))
    return NextResponse.json({ detail: "Invalid project." }, { status: 400 });
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  let body: { name?: string; url?: string };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid JSON." }, { status: 400 });
  }
  if (
    typeof body.name !== "string" ||
    !body.name.trim() ||
    body.name.length > 120 ||
    typeof body.url !== "string" ||
    !body.url.startsWith("https://") ||
    body.url.length > 500
  ) {
    return NextResponse.json(
      { detail: "A name and HTTPS destination URL are required." },
      { status: 400 },
    );
  }
  try {
    const response = await djangoFetch(
      "/control/v1/projects/" + projectId + "/destinations/",
      {
        method: "POST",
        body: JSON.stringify({ name: body.name.trim(), url: body.url.trim() }),
      },
      token,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Destination service unavailable." },
      { status: 503 },
    );
  }
}
