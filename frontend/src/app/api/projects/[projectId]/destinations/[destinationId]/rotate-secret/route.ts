import { NextRequest, NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ projectId: string; destinationId: string }> },
) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const { projectId, destinationId } = await context.params;
  if (![projectId, destinationId].every((id) => /^[a-f0-9-]{36}$/i.test(id))) {
    return NextResponse.json({ detail: "Invalid ID." }, { status: 400 });
  }
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  try {
    const response = await djangoFetch(
      "/control/v1/projects/" +
        projectId +
        "/destinations/" +
        destinationId +
        "/rotate-secret/",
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
      { detail: "Destination service unavailable." },
      { status: 503 },
    );
  }
}
