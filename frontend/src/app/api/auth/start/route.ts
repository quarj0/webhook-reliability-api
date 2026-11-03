import { NextRequest, NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { validRequestOrigin } from "@/lib/session";

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  let payload: { email?: string; workspace_name?: string };
  try {
    payload = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid request." }, { status: 400 });
  }
  if (!payload.email || typeof payload.email !== "string") {
    return NextResponse.json(
      { detail: "Email address is required." },
      { status: 400 },
    );
  }
  try {
    const response = await djangoFetch("/control/v1/auth/email/start/", {
      method: "POST",
      body: JSON.stringify({
        email: payload.email.trim(),
        workspace_name:
          typeof payload.workspace_name === "string"
            ? payload.workspace_name.trim()
            : "",
      }),
    });
    return NextResponse.json(await readResponse(response), {
      status: response.status,
    });
  } catch (error) {
    // This catch means the Next.js -> Django request failed before a usable
    // HTTP response. Log a safe diagnostic; never log email, OTPs, or tokens.
    const reason =
      error instanceof Error &&
      error.message === "HOOKSTRIDE_BACKEND_ORIGIN is required"
        ? "missing_backend_origin"
        : error instanceof TypeError
          ? "backend_fetch_failed"
          : "backend_request_exception";
    console.error("[hookstride] email-code start proxy failure", reason);
    return NextResponse.json(
      {
        detail: "Authentication service unavailable.",
        code: "AUTH_BACKEND_UNREACHABLE",
      },
      { status: 503 },
    );
  }
}
