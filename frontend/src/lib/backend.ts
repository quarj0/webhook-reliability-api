import "server-only";

function origin(): string {
  const value = process.env.HOOKSTRIDE_BACKEND_ORIGIN;
  if (!value) throw new Error("HOOKSTRIDE_BACKEND_ORIGIN is required");
  const url = new URL(value);
  if (process.env.NODE_ENV === "production" && url.protocol !== "https:") {
    throw new Error("The production Hookstride backend requires HTTPS");
  }
  return url.origin;
}

export async function djangoFetch(
  endpoint: string,
  options: RequestInit = {},
  token?: string,
): Promise<Response> {
  if (!endpoint.startsWith("/control/v1/") || endpoint.includes("..")) {
    throw new Error("Unsupported backend endpoint");
  }
  const headers = new Headers(options.headers);
  headers.set("Accept", "application/json");
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (token) headers.set("Authorization", "Bearer " + token);
  return fetch(new URL(endpoint, origin()), {
    ...options,
    headers,
    cache: "no-store",
    redirect: "manual",
  });
}

export function fetchPublicBillingCatalog(): Promise<Response> {
  return fetch(new URL("/control/v2/billing/catalog/", origin()), {
    method: "GET",
    headers: { Accept: "application/json" },
    cache: "no-store",
    // Older Workers compatibility dates reject "error" before sending.
    // The relay rejects every non-200 response and never follows Location.
    redirect: "manual",
    signal: AbortSignal.timeout(4_000),
  });
}

export async function readResponse(response: Response): Promise<unknown> {
  const type = response.headers.get("content-type") ?? "";
  if (type.includes("application/json")) return response.json();
  return { detail: response.ok ? "" : "Request failed." };
}

export function fetchPublicSourceCatalog(): Promise<Response> {
  return fetch(new URL("/api/v2/sources/catalog/", origin()), {
    headers: { Accept: "application/json" },
    cache: "no-store",
    redirect: "manual",
    signal: AbortSignal.timeout(4_000),
  });
}
