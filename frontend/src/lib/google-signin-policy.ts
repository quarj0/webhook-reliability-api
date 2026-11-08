/** Production Google OAuth stays intact; a separate dev Worker is UI-only. */
export function googleSignInEnabled(siteOrigin: string | undefined): boolean {
  // In local Next.js development, the origin can be absent. The existing
  // credential checks in the OAuth routes still fail closed without secrets.
  return !siteOrigin || siteOrigin === "https://hookstride.com";
}
