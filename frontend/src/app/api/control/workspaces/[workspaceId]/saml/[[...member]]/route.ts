import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
type Context = { params: Promise<{ workspaceId: string; member?: string[] }> };
const headers = { "Cache-Control": "private, no-store" };
const reply = (data: unknown, status: number) => NextResponse.json(data, { status, headers });

async function handle(request: NextRequest, context: Context, method: "GET" | "PUT" | "DELETE") {
  if (method !== "GET" && !validRequestOrigin(request)) return reply({ detail: "Invalid origin." }, 403);
  const { workspaceId, member = [] } = await context.params;
  const binding = member.length === 2 && member[0] === "members" && uuid.test(member[1]);
  if (!uuid.test(workspaceId) || (member.length > 0 && !binding) || (method === "DELETE" && !binding))
    return reply({ detail: "Invalid workspace operation." }, 404);
  const token = await sessionToken();
  if (!token) return reply({ detail: "Sign in again." }, 401);
  const path = "/control/v2/workspaces/" + workspaceId + "/saml/" +
    (binding ? "members/" + member[1] + "/" : "");
  let payload: unknown;
  if (method === "PUT") {
    const body = await request.json().catch(() => null);
    if (!body || typeof body !== "object" || Array.isArray(body))
      return reply({ detail: "Invalid configuration." }, 400);
    if (binding) {
      if (Object.keys(body).length !== 1 || typeof body.subject !== "string" ||
          body.subject.length < 1 || body.subject.length > 512)
        return reply({ detail: "Enter the exact persistent IdP subject." }, 400);
      payload = { subject: body.subject };
    } else {
      if (Object.keys(body).length !== 3 || typeof body.idp_entity_id !== "string" ||
          body.idp_entity_id.length > 1024 || typeof body.idp_sso_url !== "string" ||
          body.idp_sso_url.length > 2048 || typeof body.idp_signing_certificate !== "string" ||
          body.idp_signing_certificate.length > 16384)
        return reply({ detail: "Enter the three required IdP settings." }, 400);
      payload = {
        idp_entity_id: body.idp_entity_id, idp_sso_url: body.idp_sso_url,
        idp_signing_certificate: body.idp_signing_certificate,
      };
    }
  }
  try {
    const upstream = await djangoFetch(path, {
      method, ...(method === "PUT" ? { body: JSON.stringify(payload) } : {}),
      signal: AbortSignal.timeout(8000),
    }, token);
    if (upstream.status === 204) return reply({ success: true }, 200);
    if (!upstream.ok) return reply({ detail: upstream.status === 403 ?
      "Enterprise SSO requires an eligible Team plan or approved Custom agreement, workspace ownership and a fresh MFA sign-in." :
      upstream.status === 400 ? "The IdP configuration or member binding is invalid." :
      "Workspace SSO is unavailable." }, [400, 401, 403, 404, 429].includes(upstream.status) ? upstream.status : 503);
    const value = await readResponse(upstream) as Record<string, unknown>;
    if (binding) {
      if (value.membership_id !== member[1] || typeof value.bound !== "boolean")
        return reply({ detail: "Invalid member response." }, 502);
      return reply({ membership_id: value.membership_id, bound: value.bound }, 200);
    }
    if (value.workspace_id !== workspaceId || !["unconfigured", "draft", "configured"].includes(String(value.status)) ||
        typeof value.runtime_available !== "boolean")
      return reply({ detail: "Invalid workspace response." }, 502);
    // Deliberately omit any unexpected metadata fields, including certificates.
    const text = (key: string) => typeof value[key] === "string" ? value[key] : "";
    return reply({
      workspace_id: value.workspace_id, status: value.status, runtime_available: value.runtime_available,
      idp_entity_id: text("idp_entity_id"), idp_sso_url: text("idp_sso_url"),
      certificate_sha256: text("certificate_sha256"), certificate_expires_at: text("certificate_expires_at"),
      sp_metadata_url: text("sp_metadata_url"), sp_acs_url: text("sp_acs_url"), sign_in_url: text("sign_in_url"),
    }, 200);
  } catch {
    return reply({ detail: "Workspace SSO service unavailable." }, 503);
  }
}

export async function GET(request: NextRequest, context: Context) { return handle(request, context, "GET"); }
export async function PUT(request: NextRequest, context: Context) { return handle(request, context, "PUT"); }
export async function DELETE(request: NextRequest, context: Context) { return handle(request, context, "DELETE"); }
