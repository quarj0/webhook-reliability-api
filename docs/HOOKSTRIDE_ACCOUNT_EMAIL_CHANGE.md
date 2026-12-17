# Dashboard account email change

The control-plane API retains the existing authenticated `/control/v2/account/email-change/` contract.

- POST with `email`: request a six-digit verification code. The response includes `pending_email`, `expires_at` and the opaque `challenge`.
- GET: inspect the current session's pending change, or null.
- DELETE: cancel only the current session's pending change.
- POST to `/control/v2/account/email-change/confirm/` with `code` and optionally the returned `challenge`: change the email; returns `email`.

Use a fresh interactive dashboard session and, where enrolled, recent MFA. Existing code-only clients remain compatible. The code expires in 15 minutes and five incorrect attempts exhaust it. A resend replaces the previous challenge; rate limits apply. Existing explicit duplicate-address errors are preserved and target attempts are independently throttled.

The account and session are checked under the identity lock. Linked/federated, privileged operator and password-based identities are not implicitly modified. Successful confirmation revokes other interactive sessions, rotates the passwordless session marker, invalidates stale email and MFA proofs, and preserves management credentials. Pending changes from before the digest upgrade require requesting a fresh code. A bounded task removes expired and orphaned challenges.

No database migration or additional email-change endpoint namespace is required. Dashboard UI integration and actual provider delivery acceptance remain separate.
