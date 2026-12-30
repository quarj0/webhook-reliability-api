import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const headers = { "Cache-Control": "private, no-store" };
const error = (detail: string, status: number) => Response.json({ detail }, { headers, status });

export async function POST(request: Request) {
  if (!validRequestOrigin(request)) return error("Invalid origin.", 403);
  const token = await sessionToken();
  if (!token) return error("Sign in again.", 401);
  const body = await request.json().catch(() => null) as { code?: unknown } | null;
  const code = typeof body?.code === "string" ? body.code.trim() : "";
  if (code.length < 6 || code.length > 32) return error("Enter a current authenticator or recovery code.", 400);
  try {
    const response = await djangoFetch("/control/v2/security/authenticator/recovery-codes/rotate/", {
      method: "POST", body: JSON.stringify({ code }),
    }, token);
    const data = await readResponse(response) as { recovery_codes?: unknown; detail?: unknown };
    if (!response.ok) {
      return error(typeof data?.detail === "string" ? data.detail : "Could not rotate recovery codes.", response.status);
    }
    if (!Array.isArray(data?.recovery_codes) || !data.recovery_codes.length ||
      !data.recovery_codes.every(item => typeof item === "string" && item.length > 0 && item.length <= 64)) {
      return error("Invalid recovery-code response.", 502);
    }
    return Response.json({ recovery_codes: data.recovery_codes }, { headers });
  } catch {
    return error("Recovery codes are temporarily unavailable.", 503);
  }
}
