import { NextRequest, NextResponse } from "next/server";

import { boundedBackendRead } from "@/lib/bounded-backend-read";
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
  new RegExp("^projects/" + uuid + "/billing/(checkout|verify|usd-quote|usd-checkout)/$", "i"),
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


export async function GET(
  _request: NextRequest,
  context: { params: Promise<{ parts: string[] }> },
) {
  const { parts } = await context.params;
  const id = parts[1];
  const reply = (data: unknown, status: number) => NextResponse.json(data, {
    status, headers: { "Cache-Control": "private, no-store" },
  });
  if (parts.length !== 4 || parts[0] !== "projects" || !id ||
      !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(id) ||
      parts[2] !== "billing" || parts[3] !== "usd-quote") {
    return reply({ detail: "Unsupported operation." }, 404);
  }
  const token = await sessionToken();
  if (!token) return reply({ detail: "Not authenticated." }, 401);
  const upstream = await boundedBackendRead(
    signal => djangoFetch("/control/v1/projects/" + id + "/billing/usd-quote/", { signal }, token),
    response => response.json(), 5000,
  );
  if (!upstream?.ok) {
    return reply({ detail: "USD checkout unavailable." },
      upstream && [401, 403, 404, 429].includes(upstream.status) ? upstream.status : 503);
  }
  return reply(upstream.data, 200);
}
