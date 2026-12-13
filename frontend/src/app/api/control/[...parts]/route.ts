import { NextRequest, NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const uuid = "[a-f0-9-]{36}";
const allowed = [
  /^projects\/$/,
  /^security\/management-token\/$/,
  new RegExp("^security/management-tokens/" + uuid + "/revoke/$", "i"),
  /^security\/authenticator\/recovery-codes\/rotate\/$/,
  new RegExp(
    "^projects/" + uuid + "/destinations/" + uuid + "/delivery/$",
    "i",
  ),
  new RegExp("^workspaces/" + uuid + "/team/$", "i"),
  new RegExp("^workspaces/" + uuid + "/members/" + uuid + "/$", "i"),
  new RegExp("^workspaces/" + uuid + "/owner/transfer/$", "i"),
  new RegExp("^workspaces/" + uuid + "/invitations/" + uuid + "/resend/$", "i"),
  new RegExp("^workspaces/" + uuid + "/invitations/" + uuid + "/revoke/$", "i"),
  /^workspaces\/invitations\/accept\/$/,
  new RegExp("^projects/" + uuid + "/billing/(checkout|verify)/$", "i"),
  new RegExp(
    "^projects/" +
      uuid +
      "/incoming/(sources|routes|condition-routes|bindings|registration-keys)/$",
    "i",
  ),
  new RegExp(
    "^projects/" + uuid + "/incoming/sources/" + uuid + "/secret/$",
    "i",
  ),
  new RegExp(
    "^projects/" + uuid + "/incoming/registration-keys/" + uuid + "/revoke/$",
    "i",
  ),
];

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ parts: string[] }> },
) {
  if (!validRequestOrigin(request)) {
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  }
  const { parts } = await context.params;
  const route = parts.join("/") + "/";
  if (!allowed.some((pattern) => pattern.test(route))) {
    return NextResponse.json(
      { detail: "Unsupported operation." },
      { status: 404 },
    );
  }
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  let payload: unknown;
  try {
    payload = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid JSON." }, { status: 400 });
  }
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    return NextResponse.json({ detail: "Invalid payload." }, { status: 400 });
  }
  try {
    const response = await djangoFetch(
      "/control/v1/" + route,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
      token,
    );
    return NextResponse.json(await readResponse(response), {
      status: response.status === 204 ? 200 : response.status,
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Operation unavailable." },
      { status: 503 },
    );
  }
}

// Renewal cancellation is the only DELETE operation exposed by this proxy.
export async function DELETE(
  request: NextRequest,
  context: { params: Promise<{ parts: string[] }> },
) {
  if (!validRequestOrigin(request)) {
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  }
  const { parts } = await context.params;
  const route = parts.join("/") + "/";
  if (!new RegExp("^projects/" + uuid + "/billing/renewal/$", "i").test(route)) {
    return NextResponse.json({ detail: "Unsupported operation." }, { status: 404 });
  }
  const token = await sessionToken();
  if (!token) return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  try {
    const response = await djangoFetch("/control/v1/" + route, { method: "DELETE" }, token);
    return NextResponse.json(await readResponse(response), {
      status: response.status === 204 ? 200 : response.status,
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return NextResponse.json({ detail: "Operation unavailable." }, { status: 503 });
  }
}

const exactUUID = "[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}";
const conditionRoute = new RegExp(
  "^projects/" + exactUUID + "/incoming/condition-routes/" + exactUUID + "/$",
  "i",
);

export async function PATCH(
  request: NextRequest,
  { params }: { params: Promise<{ parts: string[] }> },
) {
  const reply = (data: unknown, status: number) => NextResponse.json(data, {
    status,
    headers: { "Cache-Control": "private, no-store" },
  });
  if (!validRequestOrigin(request)) return reply({ detail: "Invalid origin." }, 403);
  const route = (await params).parts.join("/") + "/";
  if (!conditionRoute.test(route)) return reply({ detail: "Unsupported operation." }, 404);
  const token = await sessionToken();
  if (!token) return reply({ detail: "Not authenticated." }, 401);
  let raw: string;
  try {
    raw = await request.text();
    if (new TextEncoder().encode(raw).length > 16384) return reply({ detail: "Conditions are too large." }, 413);
    const payload = JSON.parse(raw);
    if (!payload || typeof payload !== "object" || Array.isArray(payload) ||
        Object.keys(payload).length !== 1 || !Object.hasOwn(payload, "conditions"))
      return reply({ detail: "Send only the conditions to edit." }, 400);
  } catch {
    return reply({ detail: "Invalid JSON." }, 400);
  }
  try {
    const response = await djangoFetch("/control/v1/" + route, { method: "PATCH", body: raw }, token);
    return reply(await readResponse(response), response.status === 204 ? 200 : response.status);
  } catch {
    return reply({ detail: "Operation unavailable." }, 503);
  }
}
