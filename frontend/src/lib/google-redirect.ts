import {
  GOOGLE_DEV_ORIGIN,
  GOOGLE_PRODUCTION_ORIGIN,
  googleSignInEnabled,
  isLocalGoogleOrigin,
} from "./google-signin-policy";

/** Resolve a callback owned by the same trusted origin as the selected site. */
export function googleRedirectUri({
  explicitUri,
  siteOrigin,
  requestUrl,
  requestHost,
}: {
  explicitUri?: string;
  siteOrigin?: string;
  requestUrl: string;
  requestHost?: string | null;
}): string {
  if (!googleSignInEnabled(siteOrigin)) throw new Error("Unknown Google site.");
  const request = new URL(requestUrl);
  let origin = siteOrigin || request.origin;
  // Next's local server may normalize request.url to localhost while the
  // browser used 127.0.0.1. Use only a parsed loopback Host in local fallback.
  if (!siteOrigin && requestHost && isLocalGoogleOrigin(request.origin)) {
    const actual = new URL(request.protocol + "//" + requestHost);
    if (actual.host !== requestHost || !isLocalGoogleOrigin(actual.origin)) {
      throw new Error("Untrusted local Google callback host.");
    }
    origin = actual.origin;
  }
  const hosted = origin === GOOGLE_DEV_ORIGIN || origin === GOOGLE_PRODUCTION_ORIGIN;
  if (!hosted && (!isLocalGoogleOrigin(origin) || !isLocalGoogleOrigin(request.origin))) {
    throw new Error("Google callback requires a trusted site origin.");
  }
  const callback = new URL(explicitUri || "/api/auth/google/callback", origin);
  if (
    callback.pathname !== "/api/auth/google/callback" ||
    callback.search || callback.hash || callback.username || callback.password ||
    (hosted ? callback.origin !== origin : !isLocalGoogleOrigin(callback.origin))
  ) {
    throw new Error("Google callback does not match this environment.");
  }
  return callback.href;
}

/** Hosted flows match the canonical request URL and Host when supplied.
 * In isolated Next development, localhost normalization may differ from the
 * browser's exact loopback Host; the scheme and loopback boundary still hold.
 */
export function googleRequestMatchesCallback(
  request: { url: string; headers: Headers },
  callback: URL,
): boolean {
  const actual = new URL(request.url);
  const host = request.headers.get("host");
  if (host && host.toLowerCase() !== callback.host.toLowerCase()) return false;
  return actual.origin === callback.origin || (
    !!host &&
    actual.protocol === callback.protocol &&
    isLocalGoogleOrigin(actual.origin) &&
    isLocalGoogleOrigin(callback.origin)
  );
}
