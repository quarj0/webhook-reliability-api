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
    return NextResponse.json(
      { detail: "Invalid project ID." },
      { status: 400 },
    );
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  let body: { name?: string; expires_days?: number };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid JSON." }, { status: 400 });
  }
  if (
    !body.name ||
    typeof body.name !== "string" ||
    !Number.isInteger(body.expires_days) ||
    body.expires_days! < 1 ||
    body.expires_days! > 3650
  ) {
    return NextResponse.json(
      { detail: "Valid key name and expiry are required." },
      { status: 400 },
    );
  }
  try {
    const response = await djangoFetch(
      "/control/v1/projects/" + projectId + "/api-keys/",
      {
        method: "POST",
        body: JSON.stringify({
          name: body.name,
          expires_days: body.expires_days,
        }),
      },
      token,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
    });
  } catch {
    return NextResponse.json(
      { detail: "Backend unavailable." },
      { status: 503 },
    );
  }
}
