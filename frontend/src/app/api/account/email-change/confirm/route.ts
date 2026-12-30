import { NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";
import { emailChangeError, emailChangeGeneration, supportsEmailChange } from "@/lib/email-change-receipt";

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
    challenge?: unknown;
  } | null;
  if (!body || Object.keys(body).length !== 2 || typeof body.code !== "string" || !/^[0-9]{6}$/.test(body.code.trim()) ||
      typeof body.challenge !== "string" || !emailChangeGeneration.test(body.challenge)) {
    return NextResponse.json(
      { detail: "Enter the 6-digit verification code for the current email change." },
      { status: 400, headers },
    );
  }
  try {
    if (!(await supportsEmailChange(token))) {
      return NextResponse.json({ detail: "Email change service is unavailable." }, { status: 502, headers });
    }
    const backend = await djangoFetch(
      "/control/v2/account/email-change/confirm/",
      {
        method: "POST",
        body: JSON.stringify({ code: body.code.trim(), challenge: body.challenge }),
      },
      token,
    );
    const data = await readResponse(backend);
    if (backend.status !== 200) return NextResponse.json(emailChangeError(data), { status: backend.status, headers });
    if (!data || typeof data !== "object" || !("email" in data) || typeof data.email !== "string" || !data.email) {
      return NextResponse.json({ detail: "Could not verify the new account email." }, { status: 502, headers });
    }
    return NextResponse.json({ email: data.email }, { headers });
  } catch {
    return NextResponse.json(
      { detail: "Could not confirm email change." },
      { status: 503, headers },
    );
  }
}
