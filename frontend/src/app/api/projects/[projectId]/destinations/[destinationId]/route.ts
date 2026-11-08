import { NextRequest, NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

export async function PATCH(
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
  let body: { name?: string; url?: string; is_active?: boolean };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid JSON." }, { status: 400 });
  }
  const changes: { name?: string; url?: string; is_active?: boolean } = {};
  if (body.name !== undefined) {
    if (
      typeof body.name !== "string" ||
      !body.name.trim() ||
      body.name.length > 120
    ) {
      return NextResponse.json(
        { detail: "Invalid destination name." },
        { status: 400 },
      );
    }
    changes.name = body.name.trim();
  }
  if (body.url !== undefined) {
    if (
      typeof body.url !== "string" ||
      !body.url.startsWith("https://") ||
      body.url.length > 500
    ) {
      return NextResponse.json(
        { detail: "Invalid HTTPS URL." },
        { status: 400 },
      );
    }
    changes.url = body.url;
  }
  if (body.is_active !== undefined) {
    if (typeof body.is_active !== "boolean")
      return NextResponse.json({ detail: "Invalid status." }, { status: 400 });
    changes.is_active = body.is_active;
  }
  if (Object.keys(changes).length === 0)
    return NextResponse.json({ detail: "No valid changes." }, { status: 400 });
  try {
    const response = await djangoFetch(
      "/control/v1/projects/" +
        projectId +
        "/destinations/" +
        destinationId +
        "/",
      {
        method: "PATCH",
        body: JSON.stringify(changes),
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

export async function DELETE(
  request: NextRequest,
  context: { params: Promise<{ projectId: string; destinationId: string }> },
) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const { projectId, destinationId } = await context.params;
  if (![projectId, destinationId].every((id) => /^[a-f0-9-]{36}$/i.test(id)))
    return NextResponse.json({ detail: "Invalid ID." }, { status: 400 });
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });

  try {
    const response = await djangoFetch(
      "/control/v1/projects/" +
        projectId +
        "/destinations/" +
        destinationId +
        "/",
      { method: "DELETE" },
      token,
    );
    if (response.status === 204)
      return new NextResponse(null, { status: 204 });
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
