/** Resolve public status checks only to the approved API for this Worker.
 * Values are trusted server-side bindings, never request parameters.
 * A bad or missing binding fails closed instead of probing production.
 */
export function publicStatusUrl(
  siteOrigin: string | undefined,
  backendOrigin: string | undefined,
): string | null {
  const origins = siteOrigin === "https://hookstride.com"
    ? ["https://api.hookstride.com"]
    : siteOrigin === "https://hookstride-dev.quarjoba.workers.dev"
      ? ["https://api-dev.hookstride.com", "https://api-dev.hookstride.voteeasy.net"]
      : [];
  if (!backendOrigin || !origins.includes(backendOrigin)) return null;
  return backendOrigin + "/status/";
}
