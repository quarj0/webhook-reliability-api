import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";
import { accountSupportDenied, isAccountSupport } from "@/lib/dashboard-support-scope";

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request)) {
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  }
  if (!request.headers.get("content-type")?.startsWith("application/json")) {
    return NextResponse.json({ detail: "Expected JSON." }, { status: 415 });
  }
  let data: unknown;
  try {
    data = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid request." }, { status: 400 });
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    return NextResponse.json({ detail: "Invalid feedback." }, { status: 400 });
  }
  const input = data as Record<string, unknown>;
  if (
    typeof input.conversation !== "string" ||
    input.conversation.length > 500 ||
    typeof input.message_id !== "string" ||
    typeof input.helpful !== "boolean"
  ) {
    return NextResponse.json({ detail: "Invalid feedback." }, { status: 400 });
  }
  try {
    const token = await sessionToken();
    if (isAccountSupport(request.headers)) {
      if (!token) return accountSupportDenied(401);
    }
    const response = await djangoFetch(
      "/control/v2/support/feedback/",
      { method: "POST", body: JSON.stringify(input) },
      token ?? undefined,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Feedback could not be saved." },
      { status: 503 },
    );
  }
}
