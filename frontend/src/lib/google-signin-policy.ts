/** Only the two canonical Hookstride Workers and isolated local development offer Google OAuth. */
export const GOOGLE_PRODUCTION_ORIGIN = "https://hookstride.com";
export const GOOGLE_DEV_ORIGIN = "https://hookstride-dev.quarjoba.workers.dev";

export function isLocalGoogleOrigin(origin: string): boolean {
  try {
    const url = new URL(origin);
    return (
      url.origin === origin &&
      (url.protocol === "http:" || url.protocol === "https:") &&
      ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname)
    );
  } catch {
    return false;
  }
}

export function googleSignInEnabled(siteOrigin: string | undefined): boolean {
  return (
    !siteOrigin ||
    siteOrigin === GOOGLE_PRODUCTION_ORIGIN ||
    siteOrigin === GOOGLE_DEV_ORIGIN ||
    isLocalGoogleOrigin(siteOrigin)
  );
}

/** Fail closed rather than relay an identity from one environment to another. */
export function googleBackendMatchesSite(
  siteOrigin: string | undefined,
  backendOrigin: string | undefined,
): boolean {
  if (siteOrigin === GOOGLE_DEV_ORIGIN) {
    return backendOrigin === "https://api-dev.hookstride.com";
  }
  if (siteOrigin === GOOGLE_PRODUCTION_ORIGIN) {
    return backendOrigin === "https://api.hookstride.com";
  }
  return (!siteOrigin || isLocalGoogleOrigin(siteOrigin)) &&
    !!backendOrigin && isLocalGoogleOrigin(backendOrigin);
}
