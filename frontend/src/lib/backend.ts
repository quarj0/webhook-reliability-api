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
  return fetch(new URL("/api/v1/billing/catalog/", origin()), {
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

/** Narrow canonical production dashboard read; never broadens the v1 relay. */
export function fetchProjectAdvancedAnalytics(project: string, window: string, token: string, signal: AbortSignal): Promise<Response> {
  if (!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(project) ||
      !["1h", "24h", "7d", "30d", "90d"].includes(window) || !token) throw new Error("Unsupported analytics read");
  const path = "/control/v2/projects/" + project + "/advanced-analytics/?window=" + window;
  return fetch(new URL(path, origin()), {
    method: "GET", headers: {Accept: "application/json", Authorization: "Bearer " + token},
    cache: "no-store", redirect: "manual", signal,
  });
}

/** Read only the canonical actionable queue, never generic v1 failed history. */
export function fetchProjectDeadLetterQueue(project: string, page: number, token: string, signal: AbortSignal): Promise<Response> {
  if (!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(project) ||
      !Number.isSafeInteger(page) || page < 1 || page > 40001 || !token) throw new Error("Unsupported queue read");
  const query = new URLSearchParams({queue:"dead-letter",page:String(page),page_size:"25"});
  const path = "/control/v2/projects/" + project + "/events/?" + query;
  return fetch(new URL(path, origin()), {
    method:"GET",headers:{Accept:"application/json",Authorization:"Bearer "+token},
    cache:"no-store",redirect:"manual",signal,
  });
}
