import { NextRequest, NextResponse } from "next/server";

import { billingProject } from "@/lib/dashboard-billing-return";
import { parseDeliveryContract } from "@/lib/delivery-contract";
import { readIngressCapacity } from "@/lib/ingress-capacity";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";
import { parseWorkspaceTeam } from "@/lib/workspace-team";

const uuid = "[a-f0-9-]{36}";
const allowed = [
  /^projects\/$/,
  /^workspaces\/$/,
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
  new RegExp("^projects/" + uuid + "/billing/(checkout|flex-checkout|verify|usd-quote|usd-checkout)/$", "i"),
  new RegExp(
    "^projects/" +
      uuid +
      "/incoming/(sources|routes|bindings|registration-keys)/$",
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

type ControlRouteContext = { params: Promise<{ parts: string[] }> };
const projectSettingsPath = new RegExp("^projects/" + uuid + "/$", "i");
const routeConditionsPath = new RegExp(
  "^projects/" + uuid + "/incoming/routes/" + uuid + "/conditions/$", "i",
);

export async function POST(request: NextRequest, context: ControlRouteContext) {
  return writeJson(request, context, "POST");
}

export async function PATCH(request: NextRequest, context: ControlRouteContext) {
  return writeJson(request, context, "PATCH");
}

async function writeJson(
  request: NextRequest, context: ControlRouteContext, method: "POST" | "PATCH",
) {
  if (!validRequestOrigin(request)) {
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  }
  const { parts } = await context.params;
  const route = parts.join("/") + "/";
  if (method === "PATCH" ? !(routeConditionsPath.test(route) || projectSettingsPath.test(route)) : !allowed.some((pattern) => pattern.test(route))) {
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
      "/control/v2/" + route,
      {
        method,
        ...(method === "POST" && route === "projects/" ? {headers: {"X-Hookstride-Initial-Key": "1"}} : {}),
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
  if (!new RegExp("^projects/" + uuid + "/billing/(?:renewal|workspace-team-renewal)/$", "i").test(route)) {
    return NextResponse.json({ detail: "Unsupported operation." }, { status: 404 });
  }
  const token = await sessionToken();
  if (!token) return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  try {
    const response = await djangoFetch("/control/v2/" + route, { method: "DELETE" }, token);
    return NextResponse.json(await readResponse(response), {
      status: response.status === 204 ? 200 : response.status,
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return NextResponse.json({ detail: "Operation unavailable." }, { status: 503 });
  }
}

// Only the two authoritative renewal cancellation routes support DELETE here.
export async function DELETE(
  request: NextRequest, context: ControlRouteContext,
) {
  const reply = (data: unknown, status: number) => NextResponse.json(data, {
    status, headers: { "Cache-Control": "private, no-store" },
  });
  if (!validRequestOrigin(request)) return reply({ detail: "Invalid origin." }, 403);
  const { parts } = await context.params;
  const project = billingProject(parts[1]);
  if (parts.length !== 4 || parts[0] !== "projects" || !project ||
      parts[2] !== "billing" || !["renewal", "workspace-team-renewal"].includes(parts[3])) {
    return reply({ detail: "Unsupported operation." }, 404);
  }
  const token = await sessionToken();
  if (!token) return reply({ detail: "Not authenticated." }, 401);
  try {
    const response = await djangoFetch(`/control/v2/projects/${project}/billing/${parts[3]}/`, {
      method: "DELETE", signal: AbortSignal.timeout(7000),
    }, token);
    return reply(await readResponse(response), response.status === 204 ? 200 : response.status);
  } catch {
    return reply({ detail: "Renewal cancellation could not be confirmed." }, 503);
  }
}

export async function GET(
  _request: NextRequest,
  context: { params: Promise<{ parts: string[] }> },
) {
  const { parts } = await context.params;
  const validId = (value: string) => /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(value);
  const reply = (data: unknown, status: number) => NextResponse.json(data, {
    status, headers: { "Cache-Control": "private, no-store" },
  });
  if (parts.length === 3 && parts[0] === "workspaces" && validId(parts[1]) && parts[2] === "team") {
    const token = await sessionToken();
    if (!token) return reply({ detail: "Not authenticated." }, 401);
    const id = parts[1].toLowerCase();
    const result = await boundedBackendRead(
      signal => djangoFetch("/control/v2/workspaces/" + id + "/team/", { signal }, token),
      response => response.json(), 5000,
    );
    if (!result?.ok) return reply({ detail: "Workspace team unavailable." },
      result && [401, 403, 404, 429].includes(result.status) ? result.status : 503);
    const team = parseWorkspaceTeam(result.data, id);
    return team ? reply(team, 200) : reply({ detail: "Workspace team unavailable." }, 503);
  }
  if (parts.length === 3 && parts[0] === "projects" && validId(parts[1]) && parts[2] === "billing") {
    const token = await sessionToken();
    if (!token) return reply({ detail: "Not authenticated." }, 401);
    const project = parts[1].toLowerCase();
    const result = await boundedBackendRead(
      signal => djangoFetch(`/control/v2/projects/${project}/billing/`, { signal }, token),
      response => response.json(), 6000,
    );
    if (!result?.ok) return reply({ detail: "Payment history and offers unavailable." },
      result && [401, 403, 404, 429].includes(result.status) ? result.status : 503);
    return reply(result.data, 200);
  }
  if (parts.length === 4 && parts[0] === "projects" && validId(parts[1]) &&
      parts[2] === "billing" && parts[3] === "usd-quote") {
    const token = await sessionToken();
    if (!token) return reply({ detail: "Not authenticated." }, 401);
    const result = await boundedBackendRead(
      signal => djangoFetch("/control/v2/" + parts.join("/") + "/", { signal }, token),
      response => response.json(), 5000,
    );
    if (!result?.ok) return reply({ detail: "USD checkout unavailable." },
      result && [401, 403, 404, 429].includes(result.status) ? result.status : 503);
    return reply(result.data, 200);
  }
  // Only expose the optional capacity snapshot, not arbitrary upstream list data.
  if (parts.length === 4 && parts[0] === "projects" && validId(parts[1]) &&
      parts[2] === "incoming" && ["sources", "routes", "bindings", "registration-keys"].includes(parts[3])) {
    const token = await sessionToken();
    if (!token) return reply({ detail: "Not authenticated." }, 401);
    const result = await boundedBackendRead(
      signal => djangoFetch("/control/v2/" + parts.join("/") + "/", { signal }, token),
      response => response.json(), 4000,
    );
    if (!result?.ok) return reply({ detail: "Capacity unavailable." },
      result && [401, 403, 404, 429].includes(result.status) ? result.status : 503);
    return reply({ capacity: readIngressCapacity(result.data) }, 200);
  }
  if (parts.length !== 5 || parts[0] !== "projects" || !validId(parts[1]) ||
      parts[2] !== "destinations" || !validId(parts[3]) || parts[4] !== "delivery")
    return reply({ detail: "Unsupported operation." }, 404);
  const token = await sessionToken();
  if (!token) return reply({ detail: "Not authenticated." }, 401);
  const result = await boundedBackendRead(
    signal => djangoFetch("/control/v2/" + parts.join("/") + "/", { signal }, token),
    response => response.json(), 4000,
  );
  if (!result?.ok) return reply({ detail: "Delivery settings unavailable." },
    result && [401, 403, 404, 429].includes(result.status) ? result.status : 503);
  const contract = parseDeliveryContract(result.data, parts[3]);
  return contract ? reply({ ...contract, endpoint: parts[3] }, 200) :
    reply({ detail: "Delivery settings unavailable." }, 503);
}
