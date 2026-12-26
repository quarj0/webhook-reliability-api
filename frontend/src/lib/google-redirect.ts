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
}: {
  explicitUri?: string;
  siteOrigin?: string;
  requestUrl: string;
}): string {
  if (!googleSignInEnabled(siteOrigin)) throw new Error("Unknown Google site.");
  const request = new URL(requestUrl);
  const origin = siteOrigin || request.origin;
  const hosted = origin === GOOGLE_DEV_ORIGIN || origin === GOOGLE_PRODUCTION_ORIGIN;
  if (!hosted && !isLocalGoogleOrigin(origin)) {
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
