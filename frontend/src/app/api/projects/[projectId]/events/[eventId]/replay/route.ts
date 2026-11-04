import { NextRequest, NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ projectId: string; eventId: string }> },
) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const { projectId, eventId } = await context.params;
  if (![projectId, eventId].every((id) => /^[a-f0-9-]{36}$/i.test(id))) {
    return NextResponse.json({ detail: "Invalid ID." }, { status: 400 });
  }
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  try {
    const response = await djangoFetch(
      "/control/v1/projects/" + projectId + "/events/" + eventId + "/replay/",
      {
        method: "POST",
      },
      token,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
    });
  } catch {
    return NextResponse.json(
      { detail: "Replay service unavailable." },
      { status: 503 },
    );
  }
}
