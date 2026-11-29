import { boundedBackendRead } from "@/lib/bounded-backend-read";

// Preserve explicit non-success protocol codes (notably GO_DELIVERY_REQUIRED)
// while applying a single deadline to headers and JSON. No mutation retries.
export async function readTestResponse(fetchResponse: (signal: AbortSignal) => Promise<Response>, timeoutMs: number) {
  const result = await boundedBackendRead(async signal => {
    const response = await fetchResponse(signal);
    // Wrap the original status inside a JSON snapshot. The bounded reader's
    // usual non-success-body suppression is intentional for ordinary reads.
    const data: unknown = await response.json();
    return Response.json({ status: response.status, ok: response.ok, data });
  }, response => response.json() as Promise<{ status: number; ok: boolean; data: unknown }>, timeoutMs);
  const value = result?.data;
  if (!value || !value.data || typeof value.data !== "object" || Array.isArray(value.data)) return null;
  return value;
}
