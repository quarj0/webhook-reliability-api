import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const categories = new Set([
  "technical", "billing", "refund", "dispute", "security", "account", "other",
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
    if (text.length > 6000) return NextResponse.json({ detail: "Request too long." }, { status: 413 });
    input = JSON.parse(text) as Record<string, unknown>;
  } catch {
    return NextResponse.json({ detail: "Invalid request." }, { status: 400 });
  }
  if (!input || typeof input !== "object" || Array.isArray(input)) {
    return NextResponse.json({ detail: "Invalid request." }, { status: 400 });
  }
  if (
    typeof input.subject !== "string" || input.subject.trim().length < 5 ||
    input.subject.length > 160 ||
    typeof input.description !== "string" ||
    input.description.trim().length < 15 ||
    input.description.length > 4000 ||
    typeof input.category !== "string" || !categories.has(input.category) ||
    (input.email !== undefined && (typeof input.email !== "string" || input.email.length > 254)) ||
    (input.project_id !== undefined && typeof input.project_id !== "string") ||
    (input.payment_reference !== undefined && (typeof input.payment_reference !== "string" || input.payment_reference.length > 100)) ||
    (input.refund_reason !== undefined && (typeof input.refund_reason !== "string" || !new Set(["unused", "duplicate", "incorrect", "service", "legal", "other"]).has(input.refund_reason))) ||
    (input.category === "refund" && (typeof input.project_id !== "string" || typeof input.payment_reference !== "string" || !input.payment_reference.trim() || typeof input.refund_reason !== "string")) ||
    (input.conversation !== undefined && (typeof input.conversation !== "string" || input.conversation.length > 500))
  ) {
    return NextResponse.json({ detail: "Check the ticket details." }, { status: 400 });
  }
  try {
    const token = await sessionToken();
    const response = await djangoFetch(
      "/control/v1/support/tickets/",
      { method: "POST", body: JSON.stringify(input) },
      token ?? undefined,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return NextResponse.json({ detail: "Could not submit your ticket." }, { status: 503 });
  }
}
