import "server-only";

export const ERASURE_BROWSER_COOKIE = "hookstride_account_erasure";

export const erasureCookieOptions = {
  httpOnly: true,
  secure: process.env.NODE_ENV === "production",
  sameSite: "strict",
  path: "/api/account/deletion",
  maxAge: 15 * 60,
} as const;
