import { NextRequest, NextResponse } from "next/server";
import { validRequestOrigin } from "@/lib/session";
import { djangoFetch, readResponse } from "@/lib/backend";

const topics = new Set([
  "integration",
  "billing",
  "account",
  "security",
  "privacy",
  "other",
]);
type ContactInput = Record<string, unknown>;
// A legitimate form (including JSON escapes for all 4,000 message
// characters) fits comfortably within this byte budget.
const MAX_CONTACT_BODY_BYTES = 32 * 1024;

async function readContactBody(request: Request): Promise<string | null> {
  if (!request.body) return "";
  const reader = request.body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let size = 0;
  let text = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return text + decoder.decode();
      size += value.byteLength;
      if (size > MAX_CONTACT_BODY_BYTES) {
        void reader.cancel().catch(() => undefined);
        return null;
      }
      text += decoder.decode(value, { stream: true });
    }
  } finally {
    reader.releaseLock();
  }
}

function validEmail(email: string): boolean {
  const value = email.trim();
  if (value.length > 254 || /[\s\u0000-\u001f\u007f]/.test(value)) return false;
  // Exactly one @ and at least one non-terminal domain dot. The backend
  // still validates the actual address; this coarse syntax check is linear,
  // with no ambiguous repeated character classes or regex backtracking.
  const at = value.indexOf("@");
  if (at < 1 || at !== value.lastIndexOf("@")) return false;
  const dot = value.lastIndexOf(".");
  return dot > at + 1 && dot < value.length - 1;
}

function isValid(input: ContactInput): boolean {
  const name = input.name,
    email = input.email,
    message = input.message;
  return (
    typeof name === "string" &&
    name.trim().length > 0 &&
    name.trim().length <= 120 &&
    typeof email === "string" &&
    validEmail(email) &&
    typeof message === "string" &&
    message.trim().length >= 15 &&
    message.length <= 4000 &&
    typeof input.topic === "string" &&
    topics.has(input.topic) &&
    (input.website === undefined || typeof input.website === "string")
  );
}

// The development Django API is API-only and does not render /contact/.
// Post sanitized JSON to the backend support endpoint instead.
export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request)) {
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  }
  if (!request.headers.get("content-type")?.startsWith("application/json")) {
    return NextResponse.json({ detail: "Expected JSON." }, { status: 415 });
  }
  let fields: ContactInput;
  try {
    const body = await readContactBody(request);
    if (body === null) {
      return NextResponse.json({ detail: "Request too long." }, { status: 413 });
    }
    fields = JSON.parse(body);
    if (
      !fields ||
      typeof fields !== "object" ||
      Array.isArray(fields) ||
      !isValid(fields)
    ) {
      return NextResponse.json(
        { detail: "Check the name, email, topic and message, then try again." },
        { status: 400 },
      );
    }
  } catch {
    return NextResponse.json({ detail: "Invalid request." }, { status: 400 });
  }
  try {
    const response = await djangoFetch("/control/v2/support/contact/", {
      method: "POST",
      body: JSON.stringify(fields),
    });
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Support is temporarily unavailable." },
      { status: 503 },
    );
  }
}
