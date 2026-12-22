// This header only narrows an existing support request. Account identity and
// access still come exclusively from the verified server session.
export const accountSupportHeader = "x-hookstride-support-context";
export const accountSupportValue = "account";

export function isAccountSupport(headers: Headers) {
  return headers.get(accountSupportHeader) === accountSupportValue;
}

export function accountSupportDenied(status: 401 | 403) {
  return Response.json({ detail: status === 401
    ? "Sign in again to use account support."
    : "Account support does not include project context." }, {
    status, headers: { "Cache-Control": "private, no-store" },
  });
}
