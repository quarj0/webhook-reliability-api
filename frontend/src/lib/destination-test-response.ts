import { boundedBackendRead } from "@/lib/bounded-backend-read";

// Test submission is a protocol with meaningful error bodies, including the
// Go-runtime 409. Other bounded reads continue ignoring non-success bodies.
export async function readTestResponse(fetchResponse: (signal: AbortSignal) => Promise<Response>, timeoutMs: number) {
  const result = await boundedBackendRead<unknown>(
    fetchResponse, response => response.json(), timeoutMs, true,
  );
  if (!result || !result.data || typeof result.data !== "object" || Array.isArray(result.data)) return null;
  return { status: result.status, ok: result.ok, data: result.data };
}
