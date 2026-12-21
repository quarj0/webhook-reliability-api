import { NextResponse } from "next/server";
import { djangoFetch } from "@/lib/backend";
import { parseDestinationMTLS } from "@/lib/destination-mtls";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const headers = { "Cache-Control": "private, no-store" };
type Context = { params: Promise<{ projectId: string; destinationId: string }> };
const result = (body: unknown, status = 200) => NextResponse.json(body, { status, headers });
const denied = (status: number) => result({
  detail: status === 401 ? "Sign in again." :
    status === 403 ? "An authorized workspace administrator with a recent authenticator session is required." :
    status === 404 ? "Client certificate settings are unavailable." :
    status === 400 ? "Provide a valid client certificate and matching private key." :
    "Client certificate confirmation is unavailable. Reload its status before retrying.",
}, [400,401,403,404,409,429].includes(status) ? status : 503);

async function credentialInput(request: Request) {
  if (!request.body || !/^application\/json(?:;|$)/i.test(request.headers.get("content-type") ?? "")) return null;
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > 128 * 1024) { await reader.cancel(); return null; }
      chunks.push(value);
    }
    const raw = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) { raw.set(chunk, offset); offset += chunk.byteLength; }
    const parsed: unknown = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(raw));
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
    const data = parsed as Record<string, unknown>;
    if (Object.keys(data).length !== 2 ||
        typeof data.certificate_pem !== "string" || !data.certificate_pem || data.certificate_pem.length > 65536 ||
        typeof data.private_key_pem !== "string" || !data.private_key_pem || data.private_key_pem.length > 32768) return null;
    return { certificate_pem: data.certificate_pem, private_key_pem: data.private_key_pem };
  } catch { return null; }
}

async function relay(request: Request, context: Context, method: "GET" | "PUT" | "DELETE") {
  if (method !== "GET" && !validRequestOrigin(request)) return denied(403);
  const token = await sessionToken();
  if (!token) return denied(401);
  const { projectId, destinationId } = await context.params;
  if (!uuid.test(projectId) || !uuid.test(destinationId)) return denied(404);
  try {
    const inventory = await djangoFetch("/control/v2/projects/?environment=production", { signal: AbortSignal.timeout(5000) }, token);
    if (!inventory.ok) return denied(inventory.status);
    const projects: unknown = await inventory.json();
    if (!Array.isArray(projects)) return denied(503);
    const matches = projects.filter(p => p && p.id === projectId && p.is_active === true &&
      p.environment === "production" && typeof p.account_id === "string" && uuid.test(p.account_id));
    if (matches.length !== 1) return denied(404);
    if (!["owner", "admin"].includes(matches[0].role)) return denied(403);
    const path = `/control/v2/projects/${projectId}/destinations/${destinationId}/`;
    const destination = await djangoFetch(path, { signal: AbortSignal.timeout(5000) }, token);
    if (!destination.ok) return denied(destination.status);
    const metadata = await destination.json();
    if (!metadata || metadata.id !== destinationId || metadata.transport !== "http") return denied(404);
    const data = method === "PUT" ? await credentialInput(request) : null;
    if (method === "PUT" && !data) return denied(400);
    const response = await djangoFetch(path + "mtls/", {
      method, signal: AbortSignal.timeout(8000),
      ...(method === "PUT" ? { body: JSON.stringify(data) } : {}),
    }, token);
    if (response.status !== 200) return denied(response.status);
    const status = parseDestinationMTLS(await response.json());
    return status ? result(status) : denied(503);
  } catch { return denied(503); }
}

export function GET(request: Request, context: Context) { return relay(request, context, "GET"); }
export function PUT(request: Request, context: Context) { return relay(request, context, "PUT"); }
export function DELETE(request: Request, context: Context) { return relay(request, context, "DELETE"); }
