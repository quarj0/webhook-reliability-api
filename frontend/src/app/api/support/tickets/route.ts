import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";
import { accountSupportDenied, isAccountSupport } from "@/lib/dashboard-support-scope";

const categories = new Set([
  "technical",
  "billing",
  "refund",
  "dispute",
  "security",
  "account",
  "other",
]);

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request)) {
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  }
  if (!request.headers.get("content-type")?.startsWith("application/json")) {
    return NextResponse.json({ detail: "Expected JSON." }, { status: 415 });
  }
  let input: Record<string, unknown>;
  try {
    const text = await request.text();
    if (text.length > 6000)
      return NextResponse.json(
        { detail: "Request too long." },
        { status: 413 },
      );
    input = JSON.parse(text) as Record<string, unknown>;
  } catch {
    return NextResponse.json({ detail: "Invalid request." }, { status: 400 });
  }
  if (!input || typeof input !== "object" || Array.isArray(input)) {
    return NextResponse.json({ detail: "Invalid request." }, { status: 400 });
  }
  if (
    typeof input.subject !== "string" ||
    input.subject.trim().length < 5 ||
    input.subject.length > 160 ||
    typeof input.description !== "string" ||
    input.description.trim().length < 15 ||
    input.description.length > 4000 ||
    typeof input.category !== "string" ||
    !categories.has(input.category) ||
    (input.email !== undefined &&
      (typeof input.email !== "string" || input.email.length > 254)) ||
    (input.guest_portal !== undefined && typeof input.guest_portal !== "boolean") ||
    (input.inbox_version !== undefined && input.inbox_version !== 1) ||
    (input.project_id !== undefined && typeof input.project_id !== "string") ||
    (input.conversation !== undefined &&
      (typeof input.conversation !== "string" ||
        input.conversation.length > 500))
  ) {
    return NextResponse.json(
      { detail: "Check the ticket details." },
      { status: 400 },
    );
  }
  try {
    const token = await sessionToken();
    if (isAccountSupport(request.headers)) {
      if (!token) return accountSupportDenied(401);
      if ("project_id" in input) return accountSupportDenied(403);
    }
    if (!token) delete input.inbox_version;
    if (token || input.project_id) delete input.guest_portal;
    const response = await djangoFetch(
      "/control/v2/support/tickets/",
      { method: "POST", body: JSON.stringify(input) },
      token ?? undefined,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Could not submit your ticket." },
      { status: 503 },
    );
  }
}
