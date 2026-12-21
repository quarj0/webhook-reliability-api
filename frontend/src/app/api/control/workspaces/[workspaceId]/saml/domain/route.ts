import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { companyDomain } from "@/lib/saml-domain";
import { sessionToken, validRequestOrigin } from "@/lib/session";

type Context = { params: Promise<{ workspaceId: string }> };
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const reply = (data: unknown, status: number) => NextResponse.json(data, {
  status, headers: { "Cache-Control": "private, no-store" },
});
async function handle(request: NextRequest, context: Context, method: "GET" | "PUT" | "POST" | "DELETE") {
  if (method !== "GET" && !validRequestOrigin(request)) return reply({ detail: "Invalid origin." }, 403);
  const { workspaceId } = await context.params;
  if (!uuid.test(workspaceId)) return reply({ detail: "Invalid workspace." }, 404);
  const token = await sessionToken();
  if (!token) return reply({ detail: "Sign in again." }, 401);
  let body: string | undefined;
  if (method === "PUT") {
    const submitted = await request.json().catch(() => null);
    const domain = submitted && Object.keys(submitted).length === 1 && typeof submitted.domain === "string"
      ? companyDomain(submitted.domain) : null;
    if (!domain) return reply({ detail: "Enter an exact company domain." }, 400);
    body = JSON.stringify({ domain });
  }
  try {
    const upstream = await djangoFetch("/control/v2/workspaces/" + workspaceId + "/saml/domain/", {
      method, ...(body ? { body } : {}), signal: AbortSignal.timeout(8000),
    }, token);
    if (!upstream.ok) return reply({ detail: upstream.status === 403 ?
      "An approved SSO contract, workspace ownership and fresh MFA are required." :
      upstream.status === 400 ? "Domain proof could not be verified. Check the TXT record and try again." :
      "Domain discovery settings unavailable." },
      [400, 401, 403, 404, 429].includes(upstream.status) ? upstream.status : 503);
    const value = await readResponse(upstream) as Record<string, unknown>;
    if (!["unconfigured", "pending", "verified", "renewing", "expired"].includes(String(value.status))) return reply({ detail: "Invalid proof response." }, 502);
    const text = (key: string) => typeof value[key] === "string" ? value[key] : "";
    return reply({
      status: value.status, domain: text("domain"), txt_name: text("txt_name"),
      txt_value: text("txt_value"), proof_expires_at: text("proof_expires_at"),
      verified_until: text("verified_until"),
    }, 200);
  } catch { return reply({ detail: "Domain discovery settings unavailable." }, 503); }
}

export const GET = (r: NextRequest, c: Context) => handle(r, c, "GET");
export const PUT = (r: NextRequest, c: Context) => handle(r, c, "PUT");
export const POST = (r: NextRequest, c: Context) => handle(r, c, "POST");
export const DELETE = (r: NextRequest, c: Context) => handle(r, c, "DELETE");
