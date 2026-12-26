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

// Match the existing contact-email policy without overlapping repetitions.
// The scan is linear even for an address with many dots and no valid suffix.
function validContactEmail(raw: string): boolean {
  const email = raw.trim();
  if (email.length > 254 || /\s/.test(email)) return false;
  const at = email.indexOf("@");
  const dot = email.lastIndexOf(".");
  return (
    at > 0 &&
    email.lastIndexOf("@") === at &&
    dot > at + 1 &&
    dot < email.length - 1
  );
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
    validContactEmail(email) &&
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
    fields = await request.json();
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
    const response = await djangoFetch("/control/v1/support/contact/", {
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
