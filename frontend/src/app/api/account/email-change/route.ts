import { NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const headers = { "Cache-Control": "private, no-store" };

export async function POST(request: Request) {
  if (!validRequestOrigin(request)) {
    return NextResponse.json(
      { detail: "Invalid origin." },
      { status: 403, headers },
    );
  }
  const token = await sessionToken();
  if (!token) {
    return NextResponse.json(
      { detail: "Sign in first." },
      { status: 401, headers },
    );
  }
  const body = (await request.json().catch(() => null)) as {
    email?: unknown;
  } | null;
  if (
    typeof body?.email !== "string" ||
    !body.email.trim() ||
    body.email.trim().length > 254
  ) {
    return NextResponse.json(
      { detail: "Enter a valid email address." },
      { status: 400, headers },
    );
  }
  try {
    const backend = await djangoFetch(
      "/control/v2/account/email-change/",
      {
        method: "POST",
        body: JSON.stringify({ email: body.email.trim() }),
      },
      token,
    );
    return NextResponse.json(await readResponse(backend), {
      status: backend.status,
      headers,
    });
  } catch {
    return NextResponse.json(
      { detail: "Could not request email change." },
      { status: 503, headers },
    );
  }
}
