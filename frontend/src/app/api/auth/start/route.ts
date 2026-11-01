import { NextRequest, NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { validRequestOrigin } from "@/lib/session";

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request)) return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  let payload: { email?: string; workspace_name?: string };
  try { payload = await request.json(); } catch {
    return NextResponse.json({ detail: "Invalid request." }, { status: 400 });
  }
  if (!payload.email || typeof payload.email !== "string") {
    return NextResponse.json({ detail: "Email address is required." }, { status: 400 });
  }
  try {
    const response = await djangoFetch("/control/v1/auth/email/start/", {
      method: "POST",
      body: JSON.stringify({
        email: payload.email.trim(),
        workspace_name: typeof payload.workspace_name === "string" ? payload.workspace_name.trim() : "",
      }),
    });
    return NextResponse.json(await readResponse(response), { status: response.status });
  } catch {
    return NextResponse.json({ detail: "Authentication service unavailable." }, { status: 503 });
  }
}
