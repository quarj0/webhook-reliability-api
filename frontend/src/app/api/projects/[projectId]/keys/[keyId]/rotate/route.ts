import { NextRequest, NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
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
  let body: { expires_days?: number };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid request." }, { status: 400 });
  }
  if (
    !body || typeof body !== "object" || Array.isArray(body) ||
    (body.expires_days !== undefined &&
      (!Number.isInteger(body.expires_days) || body.expires_days < 1 || body.expires_days > 3650))
  ) {
    return NextResponse.json(
      { detail: "Expiry must be 1–3650 days." },
      { status: 400 },
    );
  }
  try {
    const response = await djangoFetch(
      "/control/v1/projects/" + projectId + "/api-keys/" + keyId + "/rotate/",
      {
        method: "POST",
        body: JSON.stringify({ expires_days: body.expires_days }),
      },
      token,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
    });
  } catch {
    return NextResponse.json(
      { detail: "API key service unavailable." },
      { status: 503 },
    );
  }
}
