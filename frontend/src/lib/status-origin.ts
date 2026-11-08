/**
 * Public status checks use an exact frontend-host allowlist rather than
 * process.env Worker bindings. Vinext may not expose these bindings through
 * process.env inside every route runtime.
 *
 * Do not use a caller-supplied URL, proxy header, or untrusted API origin.
 * An unknown domain deliberately has no upstream status target.
 */
const STATUS_BACKENDS: Readonly<Record<string, string>> = {
  "hookstride.com": "https://api.hookstride.com",
  "www.hookstride.com": "https://api.hookstride.com",
  "hookstride-dev.quarjoba.workers.dev": "https://api-dev.hookstride.com",
};

export function publicStatusUrlForHostname(hostname: string): string | null {
  const origin = Object.hasOwn(STATUS_BACKENDS, hostname)
    ? STATUS_BACKENDS[hostname]
    : undefined;
  return origin ? origin + "/status/" : null;
}
