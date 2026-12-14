// Next.js App Router example (Node.js runtime).
// Set WEBHOOK_DESTINATION_SECRET in your server-only environment.
// Implement processBusinessEvent() with your application's real DB transaction.
// Expects a standard Hookstride JSON envelope, not a raw/custom delivery body.
import { createHmac, timingSafeEqual } from "node:crypto";
import { NextRequest, NextResponse } from "next/server";

export const runtime = "nodejs";

async function processBusinessEvent(event: {
  id: string;
  type: string;
  data: Record<string, unknown>;
}): Promise<void> {
  // REQUIRED: atomically record a UNIQUE event.id and apply your app's changes.
  // Never return success before the business transaction is durably committed.
  throw new Error("Implement durable application-specific handling first");
}

export async function POST(request: NextRequest) {
  const secret = process.env.WEBHOOK_DESTINATION_SECRET;
  if (!secret)
    return NextResponse.json({ error: "Not configured" }, { status: 503 });

  const timestamp = request.headers.get("x-webhook-timestamp") ?? "";
  const supplied = request.headers.get("x-webhook-signature") ?? "";
  if (
    !/^\d{1,12}$/.test(timestamp) ||
    Math.abs(Date.now() / 1000 - Number(timestamp)) > 300
  ) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const body = Buffer.from(await request.arrayBuffer());
  const expected =
    "v1=" +
    createHmac("sha256", secret)
      .update(timestamp + ".")
      .update(body)
      .digest("hex");

  const a = Buffer.from(supplied, "utf8");
  const b = Buffer.from(expected, "utf8");
  if (a.length !== b.length || !timingSafeEqual(a, b)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  let event: { id: string; type: string; data: Record<string, unknown> };
  try {
    event = JSON.parse(body.toString("utf8"));
    // Delivery headers are unsigned; compare them with verified body fields.
    if (
      !event ||
      typeof event.id !== "string" ||
      typeof event.type !== "string" ||
      typeof event.data !== "object" ||
      !event.data ||
      Array.isArray(event.data) ||
      event.id !== request.headers.get("x-webhook-id") ||
      event.type !== request.headers.get("x-webhook-event")
    ) {
      throw new Error("Invalid");
    }
  } catch {
    return NextResponse.json({ error: "Invalid event" }, { status: 400 });
  }

  try {
    await processBusinessEvent(event);
  } catch {
    // Return a retryable error; do not acknowledge unprocessed events.
    return NextResponse.json({ error: "Delivery failed" }, { status: 503 });
  }
  return NextResponse.json({ received: true });
}
