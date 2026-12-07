import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sealToken, unsealToken, validRequestOrigin } from "@/lib/session";

const TICKET = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const SESSION = /^[A-Za-z0-9_-]{43}$/;
const COOKIE = "__Secure-hookstride_guest_support";
const MAX_SESSION_MS = 7 * 24 * 60 * 60 * 1000;
type TicketContext = { params: Promise<{ ticket: string }> };

function result(body: object, status = 200) {
  return NextResponse.json(body, {
    status,
    headers: { "Cache-Control": "private, no-store" },
  });
}

function cookie(ticket: string, maxAge: number) {
  return {
    httpOnly: true,
    secure: true,
    sameSite: "strict" as const,
    path: "/api/support/guest/" + ticket,
    maxAge,
  };
}

function rejectSession(ticket: string) {
  const response = result({ detail: "Verify your email to open this ticket." }, 401);
  response.cookies.set(COOKIE, "", cookie(ticket, 0));
  return response;
}

function guestSession(request: NextRequest, ticket: string): string | null {
  const encrypted = request.cookies.get(COOKIE)?.value;
  if (!encrypted) return null;
  const opened = unsealToken(encrypted);
  if (!opened) return null;
  try {
    const state = JSON.parse(opened);
    return state.ticket === ticket &&
      typeof state.expiresAt === "number" &&
      state.expiresAt > Date.now() &&
      state.expiresAt <= Date.now() + MAX_SESSION_MS &&
      typeof state.token === "string" &&
      SESSION.test(state.token)
      ? state.token
      : null;
  } catch {
    return null;
  }
}

function unavailable() {
  return result({ detail: "Could not reach support. Try again shortly." }, 503);
}

function throttle() {
  return result({ detail: "Too many requests. Wait a moment and try again." }, 429);
}

export async function GET(request: NextRequest, context: TicketContext) {
  const { ticket } = await context.params;
  if (!TICKET.test(ticket)) return result({ detail: "Invalid ticket." }, 400);
  const token = guestSession(request, ticket);
  if (!token) return rejectSession(ticket);
  const page = request.nextUrl.searchParams.get("page") ?? "1";
  if (!/^(?:[1-9][0-9]{0,2}|1000)$/.test(page)) {
    return result({ detail: "Invalid page." }, 400);
  }
  try {
    const upstream = await djangoFetch("/control/v1/support/guest/" + ticket + "/?page=" + page, {
      headers: { Authorization: "SupportGuest " + token },
      signal: AbortSignal.timeout(7000),
    });
    if (upstream.status === 404) return rejectSession(ticket);
    if (upstream.status === 429) return throttle();
    if (upstream.status !== 200) return unavailable();
    const data = (await readResponse(upstream)) as Record<string, unknown>;
    if (data?.id !== ticket || !Array.isArray(data.messages) ||
        typeof data.subject !== "string" || typeof data.updated_at !== "string" ||
        typeof data.description !== "string") return unavailable();
    return result({
      reference: data.reference,
      subject: data.subject,
      status: data.status,
      updated_at: data.updated_at,
      description: data.description,
      can_reply: data.can_reply === true,
      assigned: data.assigned === true,
      next_page: Number.isInteger(data.next_page) ? data.next_page : null,
      messages: data.messages.flatMap((message) =>
        message && (message.role === "human" || message.role === "customer") &&
        typeof message.id === "string" && typeof message.content === "string" &&
        typeof message.created_at === "string"
          ? [{ id: message.id, role: message.role, content: message.content, created_at: message.created_at }]
          : [],
      ),
    });
  } catch {
    return unavailable();
  }
}

export async function POST(request: NextRequest, context: TicketContext) {
  const { ticket } = await context.params;
  if (!validRequestOrigin(request)) return result({ detail: "Invalid origin." }, 403);
  if (!TICKET.test(ticket)) return result({ detail: "Invalid ticket." }, 400);
  if (request.headers.get("content-type")?.split(";")[0].trim() !== "application/json") {
    return result({ detail: "Expected JSON." }, 415);
  }
  let input: Record<string, unknown>;
  try {
    const text = await request.text();
    if (text.length > 9000) return result({ detail: "Request too long." }, 413);
    input = JSON.parse(text);
    if (!input || typeof input !== "object" || Array.isArray(input)) throw new Error();
  } catch {
    return result({ detail: "Invalid request." }, 400);
  }

  const action = input.action;
  const path = "/control/v1/support/guest/" + ticket + "/";
  const headers: Record<string, string> = {};
  let body;
  if (action === "start" && typeof input.email === "string" &&
      input.email.length <= 254 && /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(input.email)) {
    body = { email: input.email };
  } else if (action === "verify" && typeof input.code === "string" && /^[0-9]{8}$/.test(input.code)) {
    body = { code: input.code };
  } else if (action === "reply" && typeof input.message === "string" &&
      input.message.trim() && input.message.length <= 4000 && typeof input.version === "string" &&
      input.version.length <= 64 && Number.isFinite(Date.parse(input.version))) {
    const token = guestSession(request, ticket);
    if (!token) return rejectSession(ticket);
    headers.Authorization = "SupportGuest " + token;
    body = { message: input.message, version: input.version };
  } else if (action === "forget") {
    const response = result({ ok: true });
    response.cookies.set(COOKIE, "", cookie(ticket, 0));
    return response;
  } else {
    return result({ detail: "Check the details and try again." }, 400);
  }

  try {
    const upstream = await djangoFetch(path + (action === "reply" ? "" : action + "/"), {
      method: "POST",
      headers,
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(7000),
    });
    if (upstream.status === 429) return throttle();
    if (action === "start" && upstream.status === 202) return result({ ok: true }, 202);
    if (action === "verify" && upstream.status === 400) {
      return result({ detail: "The code is invalid or expired." }, 400);
    }
    if (action === "verify" && upstream.status === 200) {
      const data = (await readResponse(upstream)) as { guest_session?: string; expires_at?: string };
      const expiresAt = Date.parse(data?.expires_at ?? "");
      const remaining = Math.floor((expiresAt - Date.now()) / 1000);
      if (typeof data?.guest_session !== "string" || !SESSION.test(data.guest_session) ||
          !Number.isInteger(remaining) || remaining < 1 || remaining > MAX_SESSION_MS / 1000) {
        return unavailable();
      }
      const response = result({ ok: true });
      response.cookies.set(COOKIE, sealToken(JSON.stringify({
        ticket,
        token: data.guest_session,
        expiresAt: Math.min(expiresAt, Date.now() + MAX_SESSION_MS),
      })), cookie(ticket, remaining));
      return response;
    }
    if (action === "reply" && upstream.status === 404) return rejectSession(ticket);
    if (action === "reply" && upstream.status === 201) return result({ ok: true }, 201);
    if (action === "reply" && upstream.status === 409) {
      return result({ detail: "The ticket changed. Refresh and check before sending again." }, 409);
    }
    return unavailable();
  } catch {
    return unavailable();
  }
}
