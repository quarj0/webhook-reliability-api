import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

type Props = { params: Promise<{ ticketId: string }> };

function ticketPath(ticketId: string) {
  if (!/^[0-9a-f-]{36}$/i.test(ticketId)) return null;
  return "/control/v1/support/admin/tickets/" + ticketId + "/";
}

export async function GET(_: NextRequest, { params }: Props) {
  const path = ticketPath((await params).ticketId);
  if (!path)
    return NextResponse.json({ detail: "Invalid ticket." }, { status: 400 });
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Sign in required." }, { status: 401 });
  try {
    const response = await djangoFetch(path, {}, token);
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Ticket unavailable." },
      { status: 503 },
    );
  }
}

export async function POST(request: NextRequest, { params }: Props) {
  if (!validRequestOrigin(request)) {
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  }
  if (!request.headers.get("content-type")?.startsWith("application/json")) {
    return NextResponse.json({ detail: "Expected JSON." }, { status: 415 });
  }
  const path = ticketPath((await params).ticketId);
  if (!path)
    return NextResponse.json({ detail: "Invalid ticket." }, { status: 400 });
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Sign in required." }, { status: 401 });
  let fields: Record<string, unknown>;
  try {
    const body = await request.text();
    if (body.length > 5000)
      return NextResponse.json(
        { detail: "Request too long." },
        { status: 413 },
      );
    fields = JSON.parse(body) as Record<string, unknown>;
  } catch {
    return NextResponse.json({ detail: "Invalid request." }, { status: 400 });
  }
  if (
    !fields ||
    typeof fields !== "object" ||
    Array.isArray(fields) ||
    Object.keys(fields).some((key) => !["status", "note", "reply", "version", "reopen_reason"].includes(key)) ||
    ("reopen_reason" in fields && (
      Object.keys(fields).length !== 2 ||
      typeof fields.reopen_reason !== "string" ||
      !fields.reopen_reason.trim() || fields.reopen_reason.length > 400 ||
      typeof fields.version !== "string" || fields.version.length > 40 ||
      !Number.isFinite(Date.parse(fields.version))
    )) ||
    ("version" in fields && !("reopen_reason" in fields)) ||
    (fields.status !== undefined &&
      !["open", "in_progress", "resolved", "closed"].includes(
        String(fields.status),
      )) ||
    (fields.note !== undefined &&
      (typeof fields.note !== "string" || fields.note.length > 4000)) ||
    (fields.reply !== undefined && typeof fields.reply !== "boolean")
  ) {
    return NextResponse.json(
      { detail: "Invalid ticket update." },
      { status: 400 },
    );
  }
  try {
    const response = await djangoFetch(
      path,
      { method: "POST", body: JSON.stringify(fields) },
      token,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Could not update ticket." },
      { status: 503 },
    );
  }
}
