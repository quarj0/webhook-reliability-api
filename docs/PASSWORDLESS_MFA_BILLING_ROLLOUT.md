# Passwordless authentication, workspaces, MFA and billing

**Status: feature branch only. Not production-ready until the release gates below
pass.** Keep the current production database and application unchanged while
testing on a separate staging database. Do not overwrite/flush the database
that previously contained accounts; compare Neon project/branch/DB identity
first (the current environment reported 0 users, 0 accounts and 0 projects).

## Expected experience
- Sign up with email + workspace name, then a random **8-character one-use**
  code emailed by Resend. Paste/enter all eight characters to submit.
- Return users sign in using email + code, never a password.
- Google OIDC code + PKCE + nonce + state; Google subject is the identity key.
  A first-time Google user receives an automatically named workspace.
  Existing email accounts must confirm a one-time email code before linking.
- Owner/admin is directed to TOTP enrollment; confirmed users must provide TOTP
  (or one-use recovery code) during each new browser session. Recovery codes
  display only at enrollment. Never store raw TOTP secrets or OTPs.
- Workspace owners/admins can invite members by email and role.
  Developer manages keys, destinations and routes; Contributor can send test
  events and inspect deliveries; Viewer is read-only. Owners cannot be removed
  via member-management POST. Team and billing links are in the dashboard.

## Coolify / HTTPS prerequisites
`https://api.hookstride.voteeasy.net` must have a **trusted HTTPS** certificate
and point to the Coolify **api** service (internal port 8000). The apex
`https://hookstride.voteeasy.net` belongs to the Cloudflare frontend. Set
`DJANGO_ALLOWED_HOSTS=api.hookstride.voteeasy.net`. Compose pins `DJANGO_DEBUG=0`,
enables HTTPS redirects and secure cookies, and trusts the Coolify proxy.
Do not use HTTP for authentication, billing or webhook requests.

Add only real credentials through Coolify's environment UI; Compose forwards:
- `RESEND_API_KEY`: backend-only API key from Resend.
- `AUTH_EMAIL_FROM`: verified sender, e.g. `Hookstride <auth@yourdomain>`.
- `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET`: Google OAuth
  web application credentials. The frontend performs the authorization-code
  exchange and sends the ID token to Django for verification. Register the
  exact frontend callback `https://hookstride.voteeasy.net/api/auth/google/callback`;
  do not register the API hostname as this callback or use wildcard URIs.
- `PAYSTACK_SECRET_KEY`: backend-only Paystack secret (test key in staging).
  Configure `https://api.hookstride.voteeasy.net/billing/webhooks/paystack/` as Paystack
  webhook in its dashboard. Check the Paystack business/payment account
  supports the chosen currency and recurring needs.
- `BILLING_PLANS_JSON`: server-controlled optional pricing catalog. Example:
  `{"pro":{"amount_minor":2000,"currency":"GHS","monthly_event_quota":20000}}`.
  This is an illustrative shape, **not a recommended actual price**. Set the
  actual product prices/quotas before enabling paid checkout.

No keys should appear in source control, logs, HTML, or dashboard JSON.
The Django secret key must remain stable for sessions, challenge digests and
encrypted MFA seeds. Changing it requires a carefully coordinated secret
rotation; old encrypted MFA seeds otherwise cannot be decrypted.

## Billing design
- Direct payment channel: Paystack hosted checkout; server-calculated amount,
  local pending record, raw-body HMAC-SHA512 webhook verification, independent
  Paystack transaction verification, idempotent local settlement and quota
  update. **This first version grants prepaid 30-day periods; it is not
  automatic subscription renewal.** A daily Celery job downgrades expired
  direct periods to default quota.
- RapidAPI: existing validated proxy-secret and per-plan quota mapping.
- JoJ API: local provider/ledger field is reserved, but **the JoJ consumer
  key/usage headers must NOT be treated as a trusted provider-to-origin
  subscription assertion**. No JoJ adapter is enabled until the official
  origin authentication, payout and signed webhook/settlement contract is
  verified and tested.
- Each ProjectSubscription is locally authoritative for plan, status and
  quotas. Marketplace subscribers need an explicit trusted identity mapping,
  no double charging or unverified claims.

## Release gates (do not merge automatically)
1. `uv lock --check && uv sync --frozen --all-groups`
2. `uv run ruff check . && uv run ruff format --check .`
3. `uv run python manage.py check`
4. `uv run python manage.py makemigrations --check --dry-run`
5. `uv run pytest`
6. Run PostgreSQL staging migrations with a copy of representative historical
   accounts and confirm no user/workspace/project deletion.
7. Security review: OTP one-time race/replay, resend limits and challenge
   deletion, Google verified-email linking, CSRF/session cookies, passkey/MFA
   enrollment recovery, owner role protections, tenant isolation, Paystack
   signature + idempotency, JoJ fail-closed behavior, secrets not in logs.
8. Staging end-to-end tests with actual Resend sandbox/verified sender, Google
   OAuth test credentials, Paystack test transactions and worker.
9. Switch traffic only once trusted HTTPS is working; preserve database backup
   and prepare rollback (avoid reverting applied migrations without a plan).

Passkeys/WebAuthn and automated JoJ onboarding are **not implemented** by this
branch; TOTP/recovery is the available MFA. Paystack automatic renewal,
refund/chargeback disputes, invoice issuance and ledger reconciliation beyond
prepaid direct settlement require an additional verified billing workflow.
