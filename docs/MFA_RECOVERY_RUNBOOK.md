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
The Ops desk records triage on account/security tickets, but does not grant access or reset credentials. Manual handling remains necessary; do not promise an immediate reset or leave an undocumented bypass in production.

## Ops triage (no reset authority)

1. Claim the account/security ticket. Record the request as awaiting evidence, using a private note that contains no credentials or raw proof documents.
2. Use established independent contacts to verify ownership; a new email address, ticket reference or possession of the account mailbox is not sufficient evidence. Do not request passwords, OTPs or recovery codes.
3. Transfer the ticket to an authorized supervisor if appropriate. Use the recovery-stage queue filter to find pending cases. A supervisor may record review required or decline, with an internal explanation. Neither state authorizes credential changes.
4. Continue customer communication in the existing ticket or its email escalation channel. If independent proof is unavailable, do not restore access. Do not perform ad hoc database edits.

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

## Unverified support recovery hold (triage only)

The operator desk may record a linked account/security ticket's independent
evidence request, supervisor review, and a 72-hour **unverified hold**. A
supervisor distinct from the staff evidence requester is required to set
the hold. The assigned staff member or a supervisor can record cancellation;
closed recovery requests cannot be reopened into a hold. An unidentified
guest/contact ticket cannot enter a hold. No customer notification, MFA
credential change, account session revocation, or reset is triggered by a
hold or cancellation. Time passing does not change the unverified state.
These controls do not claim ownership verification. No independent external
evidence authority has been configured; the operator response always
reports identity unverified and reset unavailable. Never offer a
support-agent or email-only reset. A future reviewed proof service must
independently verify an established recovery contact or comparable evidence,
and require separate authorization before a real recovery can occur.
