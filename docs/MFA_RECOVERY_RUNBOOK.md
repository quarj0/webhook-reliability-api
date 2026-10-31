# Hookstride — lost authenticator and lost recovery codes

## Current behavior

A user with MFA enabled can use a saved, **single-use recovery code**
when their authenticator is unavailable. Recovery codes are generated at
enrollment; only keyed digests are stored in the database. The raw codes
are never retrievable from the server. A client-side TXT download is
available **once**, immediately after enrollment confirmation.

If both the MFA device and all recovery codes are lost, Hookstride
**does not currently provide an automated MFA reset or support-agent
reset endpoint**. An email OTP or Google sign-in alone must **not**
erase enrolled MFA. The MFA challenge links users to the Support page.
Until a reviewed recovery workflow exists, this requires manual operator
handling; do not promise an immediate reset or leave an undocumented
bypass in production.

## Requirements for a future support-assisted recovery workflow

1. Require established, independent evidence of account and workspace
   ownership, not solely the email mailbox whose access might be
   compromised. Verify membership through previously enrolled trusted
   administrators or pre-established recovery contacts as appropriate.
2. Log the request and operator decision without logging credentials.
   Apply extra safeguards, review, and a waiting period to privileged users.
3. Notify the established account contact(s) at request and completion.
4. After successful review, revoke MFA authenticator material, outstanding
   recovery codes, existing sessions and control tokens, and require a
   new enrollment before privileged access is restored.
5. Rate-limit and audit every reset attempt, including denied requests.
6. Test the lifecycle against stolen email, forged support requests,
   privileged owner lockout and multi-workspace membership.

**Important:** The above is an implementation plan, **not a live feature**.

The initial **Skip for now** UI navigates only to
`/app/security/pending/`, a restricted informational page without
workspace data. It never bypasses the existing privileged MFA middleware,
API token rules, or team/billing authorization.
