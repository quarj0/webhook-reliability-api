/** Resolve the Google callback without adding another Cloudflare Worker binding. */
export function googleRedirectUri({
  explicitUri,
  siteOrigin,
  requestUrl,
}: {
  explicitUri?: string;
  siteOrigin?: string;
  requestUrl: string;
}): string {
  return (
    explicitUri ||
    new URL("/api/auth/google/callback", siteOrigin || requestUrl).href
  );
}
