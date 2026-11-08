/**
 * Public health checks only target explicitly approved, public API endpoints.
 * Resolve the environment from the configured Worker origin first; Vinext may
 * provide an internal URL to some Next.js route handlers.
 */
const SITE_TO_BACKEND: Readonly<Record<string, string>> = {
  "hookstride.com": "https://api.hookstride.com",
  "www.hookstride.com": "https://api.hookstride.com",
  "hookstride-dev.quarjoba.workers.dev": "https://api-dev.hookstride.com",
};

const ALLOWED_DEV_BACKENDS = new Set([
  "https://api-dev.hookstride.com",
  "https://api-dev.hookstride.voteeasy.net",
]);

type PublicStatusTarget =
  | { url: string; code: "ready" }
  | { url: null; code: "unrecognized_site" | "configuration_mismatch" };

function normalizedSiteOrigin(value: string | undefined): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    if (
      url.protocol !== "https:" ||
      url.username ||
      url.password ||
      url.pathname !== "/" ||
      url.search ||
      url.hash
    ) return null;
    return url.hostname;
  } catch {
    return null;
  }
}

function hostnameOnly(value: string | null): string | null {
  if (!value) return null;
  // The Host header may include a port; normalize via URL parsing.
  try {
    const url = new URL("https://" + value);
    if (url.username || url.password || url.pathname !== "/" ||
        url.search || url.hash) return null;
    return url.hostname;
  } catch {
    return null;
  }
}

// Cloudflare Workers rejects redirect: "error" with a TypeError before sending
// the request. Manual redirects let the caller reject 3xx without following
// an untrusted Location header.
export function publicStatusFetchOptions(signal: AbortSignal): RequestInit {
  return {
    headers: { Accept: "application/json" },
    cache: "no-store",
    redirect: "manual",
    signal,
  };
}

export function publicStatusUrlForHostname(hostname: string): string | null {
  const origin = Object.hasOwn(SITE_TO_BACKEND, hostname)
    ? SITE_TO_BACKEND[hostname]
    : undefined;
  return origin ? origin + "/status/" : null;
}

export function resolvePublicStatusTarget(input: {
  requestHostname: string | null;
  hostHeader: string | null;
  configuredSiteOrigin?: string;
  configuredBackendOrigin?: string;
}): PublicStatusTarget {
  const configuredHostname = normalizedSiteOrigin(input.configuredSiteOrigin);
  const requestHostname = input.requestHostname ?? "";
  const headerHostname = hostnameOnly(input.hostHeader);

  if (input.configuredSiteOrigin && !configuredHostname) {
    return { url: null, code: "configuration_mismatch" };
  }

  const configuredBackend = configuredHostname
    ? SITE_TO_BACKEND[configuredHostname]
    : undefined;
  if (configuredHostname && !configuredBackend) {
    return { url: null, code: "configuration_mismatch" };
  }

  const requestBackend = Object.hasOwn(SITE_TO_BACKEND, requestHostname)
    ? SITE_TO_BACKEND[requestHostname]
    : undefined;
  const headerBackend = headerHostname &&
    Object.hasOwn(SITE_TO_BACKEND, headerHostname)
    ? SITE_TO_BACKEND[headerHostname]
    : undefined;

  // If the runtime also provides a recognized external hostname, it must not
  // contradict the trusted Worker binding. Do not allow a cross-environment
  // fallback from a staging Worker to production.
  const selected = configuredBackend ?? requestBackend ?? headerBackend;
  if (!selected) return { url: null, code: "unrecognized_site" };
  if ((requestBackend && requestBackend !== selected) ||
      (headerBackend && headerBackend !== selected)) {
    return { url: null, code: "configuration_mismatch" };
  }
  if (input.configuredBackendOrigin) {
    const matching = selected === "https://api-dev.hookstride.com"
      ? ALLOWED_DEV_BACKENDS.has(input.configuredBackendOrigin)
      : input.configuredBackendOrigin === selected;
    if (!matching) return { url: null, code: "configuration_mismatch" };
  }

  // Only the explicitly configured development origin may use its supported
  // legacy hostname. A browser cannot supply or override this URL.
  const backendOrigin =
    selected === "https://api-dev.hookstride.com" &&
    input.configuredBackendOrigin &&
    ALLOWED_DEV_BACKENDS.has(input.configuredBackendOrigin)
      ? input.configuredBackendOrigin
      : selected;
  return { url: backendOrigin + "/status/", code: "ready" };
}
