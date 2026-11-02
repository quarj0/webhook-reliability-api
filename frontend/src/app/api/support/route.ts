import { NextRequest, NextResponse } from "next/server";
import { validRequestOrigin } from "@/lib/session";

const topics = new Set(["integration", "billing", "account", "security", "privacy", "other"]);
type ContactInput = Record<string, unknown>;

function isValid(input: ContactInput): boolean {
  const name = input.name, email = input.email, message = input.message;
  return typeof name === "string" && name.trim().length > 0 && name.trim().length <= 120
    && typeof email === "string" && email.trim().length <= 254
    && /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())
    && typeof message === "string" && message.trim().length >= 15 && message.length <= 4000
    && typeof input.topic === "string" && topics.has(input.topic)
    && (input.website === undefined || typeof input.website === "string");
}

// Reuse Django's existing ContactForm, Resend integration and spam controls instead of
// creating an independent support mail path in Next.js. Django's CSRF cookie and masked
// input token must come from the same GET response before sending a form POST.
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
    if (!fields || typeof fields !== "object" || Array.isArray(fields) || !isValid(fields)) {
      return NextResponse.json({ detail: "Check the name, email, topic and message, then try again." }, { status: 400 });
    }
  } catch {
    return NextResponse.json({ detail: "Invalid request." }, { status: 400 });
  }
  if (fields.website) {
    return NextResponse.json({ detail: "Your message has been submitted." });
  }
  const configured = process.env.HOOKSTRIDE_BACKEND_ORIGIN;
  if (!configured) return NextResponse.json({ detail: "Support is temporarily unavailable." }, { status: 503 });
  try {
    const origin = new URL(configured);
    if (process.env.NODE_ENV === "production" && origin.protocol !== "https:") {
      throw new Error("Backend must be HTTPS in production");
    }
    const url = new URL("/contact/", origin);
    const challenge = await fetch(url, { cache: "no-store", redirect: "manual" });
    if (!challenge.ok) throw new Error("Contact form is unavailable");
    const html = await challenge.text();
    const csrf = html.match(/name=["']csrfmiddlewaretoken["'][^>]*value=["']([^"']+)["']/)?.[1]
      || html.match(/value=["']([^"']+)["'][^>]*name=["']csrfmiddlewaretoken["']/)?.[1];
    const cookie = challenge.headers.getSetCookie()
      .map(value => value.split(";")[0]).filter(Boolean).join("; ");
    if (!csrf || !cookie) throw new Error("Missing Django CSRF credentials");
    const payload = new URLSearchParams();
    for (const key of ["name", "email", "topic", "message", "website"]) {
      payload.set(key, String(fields[key] || ""));
    }
    payload.set("csrfmiddlewaretoken", csrf);
    const response = await fetch(url, {
      method: "POST", cache: "no-store", redirect: "manual",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
        Cookie: cookie,
        Origin: origin.origin,
        Referer: url.href,
      },
      body: payload,
    });
    if (response.status !== 200) throw new Error("Django rejected the contact request");
    const result = await response.text();
    if (result.includes('class="contact-success"')) {
      return NextResponse.json({ detail: "Your message has been submitted." });
    }
    if (result.includes("Please wait a minute")) {
      return NextResponse.json({ detail: "Please wait a minute before sending another message." }, { status: 429 });
    }
    return NextResponse.json({ detail: "Support is temporarily unavailable. Please retry later." }, { status: 503 });
  } catch {
    return NextResponse.json({ detail: "Could not send the message. Please retry later." }, { status: 503 });
  }
}
