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

// The legacy Django invitation journey supports first-time invitees and binds
// the token to its own browser session before starting email verification.
export function workspaceInvitationSignInUrl(token: string): string {
  if (!/^[A-Za-z0-9_-]{20,128}$/.test(token)) {
    throw new Error("Invalid invitation token");
  }
  const url = new URL("/app/invitations/accept/", origin());
  url.searchParams.set("token", token);
  return url.href;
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

export async function readResponse(response: Response): Promise<unknown> {
  const type = response.headers.get("content-type") ?? "";
  if (type.includes("application/json")) return response.json();
  return { detail: response.ok ? "" : "Request failed." };
}
