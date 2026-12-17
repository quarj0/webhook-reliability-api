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
    code?: unknown;
  } | null;
  if (typeof body?.code !== "string" || !/^[0-9]{6}$/.test(body.code.trim())) {
    return NextResponse.json(
      { detail: "Enter the 6-digit verification code." },
      { status: 400, headers },
    );
  }
  try {
    const backend = await djangoFetch(
      "/control/v2/account/email-change/confirm/",
      {
        method: "POST",
        body: JSON.stringify({ code: body.code.trim() }),
      },
      token,
    );
    return NextResponse.json(await readResponse(backend), {
      status: backend.status,
      headers,
    });
  } catch {
    return NextResponse.json(
      { detail: "Could not confirm email change." },
      { status: 503, headers },
    );
  }
}
