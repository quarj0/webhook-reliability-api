# Backup passkey MFA recovery

This opt-in account capability is not a billable or workspace entitlement.
The server defaults to disabled while integrating and reviewing the frontend.
Set `HOOKSTRIDE_BACKUP_PASSKEY_RECOVERY_ENABLED=1` only on the reviewed
development deployment after verifying the canonical HTTPS frontend origin
`HOOKSTRIDE_FRONTEND_ORIGIN=https://hookstride-dev.quarjoba.workers.dev`.
The RP ID is that exact hostname, not the API host, a wildcard, an
untrusted Host or a project identifier. Production is a distinct origin and
requires independent reviewed deployment and positive acceptance. A key
enrolled on dev is not a production authenticator. The three development Compose manifests explicitly
forward the setting with a default of `0`; the production manifest does not
forward this development switch. Verify the effective settings inside the
actual development API container before and after any authorized change.
Set the development variable back to `0` and redeploy after isolated
acceptance if commissioning is not yet authorized.

## User path

A locally MFA-verified dashboard session and fresh authenticator/recovery
code are required to add or revoke a backup passkey. Existing account-wide
control session auth, CSRF, secure transport and MFA policy remain in force;
ordinary project keys, account management credentials and workspace SAML
sessions cannot enroll a global recovery credential. Credential ID and
opaque account user handle are bound to the exact user and RP.

After a normal primary sign-in, the pending MFA challenge can request a
backup passkey assertion. Verified WebAuthn uses the pinned maintained
py_webauthn implementation, exact challenge, expected RP ID and origin,
user presence and user verification, rejects cross-origin embeds, and
requires the selected credential from that user. Nonzero counters must
advance; authenticators which consistently report zero are supported
with single-use server-side challenge fencing. Challenge and recovery
proofs are short-lived, single-purpose and bound to the existing primary
sign-in proof. They are never API/session credentials.

A successful assertion does not disable or replace MFA, and issues no
session. The user must first enroll and verify a new TOTP authenticator,
whose encrypted seed is stored only in a temporary recovery proof.
Only the successful replacement TOTP transaction swaps the old secret,
recovery codes and replay counter, preserving a confirmed MFA state before
and after; revokes all user control/management and SAML session tokens;
invalidates outstanding SAML handoffs and backup passkey challenges; and
changes the recovery generation so existing primary-sign-in challenges and
legacy browser sessions cannot be used. Existing project credentials and
workspace members are untouched. New recovery codes are returned once,
and the user must sign in again with their replacement authenticator.
A periodic bounded retention task removes expired temporary proofs.
Do not write raw credentials or recovery codes to logs or support tickets.

Recovery credentials are never accepted as ordinary login credentials. A
user lacking a registered backup passkey and all ordinary MFA factors
cannot use this flow. Staff/superuser recovery is excluded from this
customer feature.

## Independently verified support recovery (not activated)

Existing account/security ticket triage is not proof of identity, nor a
reset permission. Email OTP, Google OIDC sign-in, workspace SAML assertions,
payment screenshots, ticket ownership and a single staff decision are not
sufficient independent proof. Existing Google and SAML integrations do
not enforce a separately pre-enrolled phishing-resistant recovery factor;
SAML also cannot grant a globally scoped account recovery.

Before activating any support-assisted recovery, provision an explicit
independent evidence authority (e.g. a pre-enrolled independent trusted
contact or reviewed enterprise assurance policy), require two independently
authenticated authorized reviewers with verified evidence and exact account
membership scope, and notify established contacts at start/review/completion.
Apply a proposed 72-hour owner/admin waiting period, allow cancellation
through an existing current factor or verified operator, rate limit, and
audit without logging proof artifacts. An unverified ticket must not
lock or reset the account; when no independent proof authority is available
the workflow remains fail-closed. A time delay or dual staff note alone
must never grant authorization. Privileged users must re-enroll their
authenticator before access. The real reset must reuse the same atomic
generation/revocation and mandatory replacement-factor boundary, rather
than mark MFA disabled or issue a dashboard token as a side effect.

## Acceptance

Run `tests/test_backup_passkey_recovery.py` on disposable PostgreSQL with
existing MFA and SAML regressions. Tests construct real ephemeral ES256
attestation and assertion proof, checking exact RP/origin, user
verification, credential ownership, counter rollback, replay, stale login
proof and all old session revocation. Before turning on the capability,
verify the accepted frontend uses the actual account and MFA challenge
entrypoints, no browser persistence of secret/proof, one-time codes, a
successful dev browser enrollment and lost-device scenario on a disposable
account, and fail-closed cross-RP and wrong-origin behavior. Do not enroll
a live customer's passkey or manipulate an actual customer account for
acceptance. Cloud browser automation cannot operate a user's WebAuthn
authenticator; use isolated hosted virtual authenticator fixtures and
authorized user-driven live dev acceptance where needed.
