import { NextRequest, NextResponse } from "next/server";
import { accountProfile } from "@/lib/account-profile";
import { djangoFetch } from "@/lib/backend";
import { cloudflareVisitorIp, publicSessionIp } from "@/lib/login-metadata-values";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const headers = { "Cache-Control": "private, no-store" };
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
type Row = Record<string, unknown>;
const record = (value: unknown): value is Row =>
  !!value && typeof value === "object" && !Array.isArray(value);
const reply = (data: unknown, status = 200) => NextResponse.json(data, { status, headers });
const failure = (status: number) => reply({
  detail: status === 401 ? "Session expired. Sign in again." :
    status === 403 ? "Permission denied. Sign in again if required." :
    status === 404 ? "Resource unavailable." :
    status === 400 ? "Invalid account request." :
    status === 429 ? "Too many requests. Try again shortly." :
    "Account service unavailable. Try again.",
}, [400, 401, 403, 404, 405, 409, 429].includes(status) ? status : 503);

async function read(token: string, path: string, init: RequestInit = {}) {
  try {
    const response = await djangoFetch(
      path, { ...init, signal: AbortSignal.timeout(8000) }, token,
    );
    return { status: response.status, data: await response.json().catch(() => null) as unknown,
      allow: response.headers.get("allow") ?? "" };
  } catch { return { status: 503, data: null, allow: "" }; }
}

function sessionPage(value: unknown, page: number, currentIp: string | null) {
  if (!record(value) || !Array.isArray(value.sessions) ||
    typeof value.has_more !== "boolean" ||
    (value.has_more ? value.next_page !== page + 1 : value.next_page !== null)) return null;
  const sessions = [];
  for (const item of value.sessions) {
    if (!record(item) || typeof item.id !== "string" || !uuid.test(item.id) ||
      typeof item.current !== "boolean" ||
      ![item.device, item.ip, item.metadata_source, item.last_active].every(
        field => field === null || typeof field === "string",
      ) || typeof item.created_at !== "string" || typeof item.expires_at !== "string") return null;
    sessions.push({
      id: item.id, current: item.current, device: item.device,
      ip: publicSessionIp(item.ip, item.metadata_source),
      // This request proves the current network only, never a past login address.
      ...(item.current && currentIp ? {current_ip: currentIp} : {}),
      metadata_source: item.metadata_source, last_active: item.last_active,
      created_at: item.created_at, expires_at: item.expires_at,
    });
  }
  return { sessions, has_more: value.has_more, next_page: value.next_page };
}

async function supports(token: string, path: string, ...methods: string[]) {
  const response = await read(token, path, { method: "OPTIONS" });
  return response.status === 200 && methods.every(method => response.allow.split(",").some(item => item.trim() === method));
}

// Account identity and sessions are shared by environments, never project-scoped.
export async function GET(request: NextRequest) {
  const token = await sessionToken();
  if (!token) return failure(401);
  const query = request.nextUrl.searchParams;
  const page = query.get("page") ?? "1";
  if (!/^[1-9]\d{0,3}$/.test(page) ||
    [...query.keys()].some(key => key !== "page" || query.getAll(key).length !== 1))
    return failure(400);
  const [me, sessions, canEdit, canDelete, canChangeEmail, canConfirmEmail] = await Promise.all([
    read(token, "/control/v2/me/"),
    read(token, "/control/v2/security/sessions/?page=" + page + "&page_size=50"),
    supports(token, "/control/v2/me/", "PATCH"),
    supports(token, "/control/v2/account/deletion/", "DELETE"),
    supports(token, "/control/v2/account/email-change/", "GET", "POST", "DELETE"),
    supports(token, "/control/v2/account/email-change/confirm/", "POST"),
  ]);
  if (me.status !== 200) return failure(me.status);
  const user = record(me.data) ? accountProfile(me.data.user) : null;
  if (!user) return failure(502);
  if (sessions.status === 401) return failure(401);
  const pageData = sessions.status === 200 ? sessionPage(sessions.data, Number(page),
    cloudflareVisitorIp(request, process.env.HOOKSTRIDE_LOGIN_METADATA_EDGE,
      process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN)) : null;
  return reply({ user, session_page: pageData, capabilities: { profile: canEdit, deletion: canDelete, emailChange: canChangeEmail && canConfirmEmail } });
}

export async function PATCH(request: NextRequest) {
  if (!validRequestOrigin(request)) return failure(403);
  const token = await sessionToken();
  if (!token) return failure(401);
  const body: unknown = await request.json().catch(() => null);
  if (!record(body) || Object.keys(body).length !== 1 ||
    typeof body.full_name !== "string" || !body.full_name.trim() || body.full_name.length > 301 ||
    [...body.full_name].some(char => char.charCodeAt(0) < 32 || char.charCodeAt(0) === 127))
    return failure(400);
  const response = await read(token, "/control/v2/me/", {
    method: "PATCH", body: JSON.stringify({ full_name: body.full_name.trim() }),
  });
  if (response.status !== 200) return failure(response.status);
  const user = accountProfile(response.data);
  return user ? reply({ user }) : failure(502);
}

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request)) return failure(403);
  const token = await sessionToken();
  if (!token) return failure(401);
  const body: unknown = await request.json().catch(() => null);
  if (!record(body) || Object.keys(body).length !== 1 ||
    typeof body.session_id !== "string" || !uuid.test(body.session_id)) return failure(400);
  // The backend enforces ownership, current session exclusion, and revocation.
  const response = await read(token, "/control/v2/security/sessions/" + body.session_id + "/revoke/", {
    method: "POST",
  });
  return response.status === 204 ? new NextResponse(null, { status: 204, headers }) : failure(response.status);
}
