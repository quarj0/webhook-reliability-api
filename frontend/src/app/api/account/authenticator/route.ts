import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

const headers = { "Cache-Control": "private, no-store" };

// Discover the exact operations on the connected backend. An older deployment
// may serve the status endpoint without supporting settings enrollment.
async function supportsPost(token: string, path: string) {
  try {
    const response = await djangoFetch(path, { method: "OPTIONS", signal: AbortSignal.timeout(5000) }, token);
    return response.ok && (response.headers.get("allow") ?? "").split(",").some(method => method.trim() === "POST");
  } catch {
    return false;
  }
}

export async function GET() {
  const token = await sessionToken();
  if (!token) return Response.json({ detail: "Sign in again." }, { status: 401, headers });
  try {
    const response = await djangoFetch("/control/v2/security/authenticator/", {}, token);
    if (!response.ok) {
      return Response.json({ detail: "Authenticator settings are unavailable." }, {
        status: response.status === 401 ? 401 : 503, headers,
      });
    }
    const data = await readResponse(response) as { enabled?: unknown; can_disable?: unknown };
    if (typeof data?.enabled !== "boolean") {
      return Response.json({ detail: "Invalid authenticator response." }, { status: 502, headers });
    }
    const canEnable = !data.enabled && await supportsPost(token, "/control/v2/security/authenticator/start/");
    const canDisable = data.enabled && data.can_disable === true &&
      await supportsPost(token, "/control/v2/security/authenticator/disable/");
    const canRotate = data.enabled &&
      await supportsPost(token, "/control/v2/security/authenticator/recovery-codes/rotate/");
    return Response.json({
      enabled: data.enabled, can_enable: canEnable, can_disable: canDisable, can_rotate: canRotate,
    }, { headers });
  } catch {
    return Response.json({ detail: "Authenticator settings are unavailable." }, { status: 503, headers });
  }
}
