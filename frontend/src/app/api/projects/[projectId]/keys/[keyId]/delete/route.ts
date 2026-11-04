import { NextRequest, NextResponse } from "next/server";

import { djangoFetch } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ projectId: string; keyId: string }> },
) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const { projectId, keyId } = await context.params;
  if (![projectId, keyId].every((id) => /^[a-f0-9-]{36}$/i.test(id))) {
    return NextResponse.json({ detail: "Invalid ID." }, { status: 400 });
  }
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  try {
    const response = await djangoFetch(
      "/control/v1/projects/" + projectId + "/api-keys/" + keyId + "/delete/",
      {
        method: "POST",
      },
      token,
    );
    return response.ok
      ? NextResponse.json({ success: true })
      : NextResponse.json(
          { detail: "Could not delete key." },
          { status: response.status },
        );
  } catch {
    return NextResponse.json(
      { detail: "API key service unavailable." },
      { status: 503 },
    );
  }
}
