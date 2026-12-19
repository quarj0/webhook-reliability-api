import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

const headers = { "Cache-Control": "private, no-store" };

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
    return Response.json({ enabled: data.enabled, can_disable: data.enabled && data.can_disable === true }, { headers });
  } catch {
    return Response.json({ detail: "Authenticator settings are unavailable." }, { status: 503, headers });
  }
}
