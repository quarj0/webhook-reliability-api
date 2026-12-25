import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";
import { accountSupportDenied, isAccountSupport } from "@/lib/dashboard-support-scope";
import { HUMAN_HANDOFF_MESSAGE } from "@/lib/support-handoff";

export const dynamic = "force-dynamic";

function validInput(value: unknown): value is Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const data = value as Record<string, unknown>;
  if (data.handoff_request_id !== undefined) {
    if (Object.keys(data).some(key => !["message", "handoff_request_id", "project_id", "conversation", "handoff_topic", "event_id"].includes(key)) ||
      data.message !== HUMAN_HANDOFF_MESSAGE || typeof data.handoff_request_id !== "string" ||
      !/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(data.handoff_request_id) ||
      (data.handoff_topic !== undefined && (typeof data.handoff_topic !== "string" ||
        !["billing", "account", "integration", "other"].includes(data.handoff_topic)))) return false;
    if (data.event_id !== undefined && !data.project_id) return false;
  } else if ("handoff_topic" in data) return false;
  return (
    typeof data.message === "string" &&
    data.message.trim().length >= 1 &&
    data.message.length <= 1200 &&
    (data.conversation === undefined ||
      (typeof data.conversation === "string" &&
        data.conversation.length <= 500)) &&
    (data.project_id === undefined ||
      (typeof data.project_id === "string" &&
        /^[0-9a-f-]{36}$/i.test(data.project_id))) &&
    (data.event_id === undefined ||
      (typeof data.event_id === "string" &&
        /^[0-9a-f-]{36}$/i.test(data.event_id)))
  );
}

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request)) {
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  }
  if (!request.headers.get("content-type")?.startsWith("application/json")) {
    return NextResponse.json({ detail: "Expected JSON." }, { status: 415 });
  }
  let data: unknown;
  try {
    const text = await request.text();
    if (text.length > 3000)
      return NextResponse.json(
        { detail: "Message too long." },
        { status: 413 },
      );
    data = JSON.parse(text);
  } catch {
    return NextResponse.json({ detail: "Invalid request." }, { status: 400 });
  }
  if (!validInput(data)) {
    return NextResponse.json(
      { detail: "Enter a shorter support question." },
      { status: 400 },
    );
  }
  try {
    const token = await sessionToken();
    if (isAccountSupport(request.headers)) {
      if (!token) return accountSupportDenied(401);
      if ("project_id" in data) return accountSupportDenied(403);
    }
    if (data.handoff_request_id !== undefined && !token) {
      return NextResponse.json({ detail: "Sign in to verify your identity before requesting human support." },
        { status: 401, headers: {
          "Cache-Control": "private, no-store",
          // Issued only here, before any handoff request reaches the backend.
          "X-Hookstride-Handoff-Rejected": "authentication",
        } });
    }
    const response = await djangoFetch(
      "/control/v2/support/ai/",
      { method: "POST", body: JSON.stringify(data) },
      token ?? undefined,
    );
    if (!response.ok) {
      return NextResponse.json(await readResponse(response), {
        status: response.status,
        headers: { "Cache-Control": "no-store" },
      });
    }
    if (!response.body) {
      return NextResponse.json(
        { detail: "No response from support." },
        { status: 503 },
      );
    }
    return new Response(response.body, {
      status: 200,
      headers: {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-store, no-transform",
        "X-Content-Type-Options": "nosniff",
      },
    });
  } catch {
    return NextResponse.json(
      { detail: "Support is temporarily unavailable." },
      { status: 503 },
    );
  }
}

export async function GET(request: NextRequest) {
  const conversation = request.nextUrl.searchParams.get("conversation") ?? "";
  const project = request.nextUrl.searchParams.get("project_id") ?? "";
  const history = request.nextUrl.searchParams.get("history") === "1";
  if (
    conversation.length > 500 ||
    (project && !/^[0-9a-f-]{36}$/i.test(project))
  ) {
    return NextResponse.json(
      { detail: "Invalid conversation request." },
      { status: 400 },
    );
  }
  try {
    const token = await sessionToken();
    if (isAccountSupport(request.headers)) {
      if (!token) return accountSupportDenied(401);
      if (request.nextUrl.searchParams.has("project_id")) return accountSupportDenied(403);
    }
    if (!conversation && !token) {
      return NextResponse.json(
        history ? { conversations: [] } : { messages: [] },
        { headers: { "Cache-Control": "no-store" } },
      );
    }
    const params = new URLSearchParams();
    if (history) params.set("history", "1");
    if (conversation && !history) params.set("conversation", conversation);
    if (project) params.set("project_id", project);
    const response = await djangoFetch(
      "/control/v2/support/ai/?" + params.toString(),
      {},
      token ?? undefined,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Could not load this conversation." },
      { status: 503 },
    );
  }
}

export async function DELETE(request: NextRequest) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  if (!request.headers.get("content-type")?.startsWith("application/json"))
    return NextResponse.json({ detail: "Expected JSON." }, { status: 415 });
  let data: Record<string, unknown>;
  try {
    const text = await request.text();
    if (text.length > 2000)
      return NextResponse.json(
        { detail: "Request too large." },
        { status: 413 },
      );
    data = JSON.parse(text);
    if (
      !data ||
      typeof data !== "object" ||
      Array.isArray(data) ||
      (data.project_id !== undefined &&
        (typeof data.project_id !== "string" ||
          !/^[0-9a-f-]{36}$/i.test(data.project_id))) ||
      !(
        (data.clear_history === true && data.conversation === undefined) ||
        (data.clear_history !== true &&
          typeof data.conversation === "string" &&
          data.conversation.length > 0 &&
          data.conversation.length <= 500)
      )
    )
      return NextResponse.json(
        { detail: "Invalid deletion request." },
        { status: 400 },
      );
  } catch {
    return NextResponse.json(
      { detail: "Invalid deletion request." },
      { status: 400 },
    );
  }
  try {
    const token = await sessionToken();
    if (isAccountSupport(request.headers)) {
      if (!token) return accountSupportDenied(401);
      if ("project_id" in data) return accountSupportDenied(403);
    }
    if (data.clear_history === true && !token)
      return NextResponse.json(
        { detail: "Sign in to clear saved history." },
        { status: 401 },
      );
    const response = await djangoFetch(
      "/control/v2/support/ai/",
      {
        method: "DELETE",
        body: JSON.stringify(data),
      },
      token ?? undefined,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json(
      {
        detail:
          "Could not confirm deletion. Refresh history before trying again.",
      },
      {
        status: 503,
        headers: { "Cache-Control": "no-store" },
      },
    );
  }
}
