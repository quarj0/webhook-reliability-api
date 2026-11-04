# Hookstride deployed-development QA (Google excluded)

Targets:
- Frontend: https://hookstride-dev.quarjoba.workers.dev
- Backend: https://api-dev.hookstride.voteeasy.net

## Automated read-only checks

The GitHub workflow 'Deployed development smoke - read-only' checks deployed Django health/ready,
unauthenticated API access, public frontend routes/assets, dashboard sign-in redirect,
theme persistence and horizontal overflow at widths 320–1440px.
It does not submit credentials, deliver email, create accounts/events, or test Google.

To run on a machine with internet access:
  cd frontend
  pnpm install --frozen-lockfile
  pnpm exec playwright install chromium
  pnpm exec playwright test --config=playwright.live.config.ts

## Real email OTP and MFA acceptance

Use a dedicated QA email inbox under the tester's control and a QA workspace.
Never put OTP, recovery codes or API keys in GitHub, CI logs or screenshots.

1. Existing account: in a fresh private session open /login; submit the registered
   QA email. Confirm the real OTP is delivered to that inbox. Verify OTP within
   expiry/attempt limits and that the session proceeds to MFA or dashboard.
2. Unknown account: try sign-in with a new QA address that has never signed up.
   Neutral verification text may be shown, but NO email should be delivered,
   no account/challenge should be created, and no MFA enrollment should appear.
   Confirm suppression using backend email/provider logs, not only the UI.
3. Signup: explicitly select signup, verify its email OTP is delivered, then
   enroll MFA with QR and TOTP. Confirm the manual setup key produces the same
   authenticator code. Download recovery codes securely.
4. MFA: reject an invalid TOTP, accept a valid one, rotate recovery codes after
   MFA verification, reject previously issued codes and permit a fresh unused
   recovery code exactly once.
5. Session protection: sign out, verify protected pages redirect to login;
   confirm the expired OTP and revoked recovery code no longer work.
6. Visual checks: repeat at 320, 360, 390, 430 and 1024px in both themes.

Google sign-in is EXCLUDED. Email delivery, OTP and MFA are IN SCOPE and must
be tested with an accessible mailbox; no successful end-to-end claim without it.

## Authenticated webhook Activity QA (separate controlled test)

1. Create an isolated QA project and a destination receiver under your control.
2. Post one synthetic event with a unique idempotency key; confirm it arrives.
3. Verify project Activity shows status, attempt count, response status and
   duration, and all request/response secrets remain redacted.
4. Inspect CSV/JSON exports; a different workspace must not read the QA data.
5. Retry the same idempotency key; verify duplicate suppression.
6. On a controlled receiver only, simulate HTTP 500 and 429 before HTTP 200
   to inspect backoff and recovery; do not use customer event destinations.
7. Revoke and delete temporary credentials and destinations after verification.

A passing offline CI job is not proof that deployed services are healthy.

## Authenticated read-only QA against an existing account

Generate a short-lived MFA-verified management token from the signed-in
development dashboard at /dashboard/control-token. The token is displayed
only once. Use an isolated QA project in the same account. Never send the token
or screenshots containing it through chat or put it in GitHub secrets/logs.

From the repository root, on the branch containing this QA runner:

```bash
cd frontend
read -r -s -p 'Temporary management token: ' HOOKSTRIDE_QA_CONTROL_TOKEN; echo
read -r -p 'QA project UUID: ' HOOKSTRIDE_QA_PROJECT_ID
read -r -p 'Existing account email: ' HOOKSTRIDE_QA_EMAIL
HOOKSTRIDE_QA_CONTROL_TOKEN="$HOOKSTRIDE_QA_CONTROL_TOKEN" \
HOOKSTRIDE_QA_PROJECT_ID="$HOOKSTRIDE_QA_PROJECT_ID" \
HOOKSTRIDE_QA_EMAIL="$HOOKSTRIDE_QA_EMAIL" \
node scripts/live-account-qa.mjs
unset HOOKSTRIDE_QA_CONTROL_TOKEN
```

The script requires the token to match the nominated account, checks
billing plans/history, destination listing and safe details, incoming sources,
routes and bindings, Activity details/filters and CSV/JSON exports, and
billing isolation if there is another accessible project. It does not create
anything, alter subscriptions, initialize Paystack or expose token values.

## Controlled write-mode manual QA (requires sandbox and QA receiver)

Only proceed after confirming dev uses **Paystack TEST keys**, not production
keys, and has a disposable QA project/receiver that the owner controls.

1. For payment: choose a paid plan from the QA project's Billing page,
   finish the checkout with Paystack's official sandbox/test payment method,
   then verify plan, quota and payment history change only in that project.
   Check that verification of that reference from another project fails.
2. For outgoing destinations: create a destination targeting a temporary QA
   webhook receiver; send a unique synthetic event. Confirm receipt,
   signature, 2xx status, attempt details, idempotency and retries.
3. For incoming: create a custom signed source with rules routing to that
   QA destination; submit a valid signed event and confirm the expected
   Activity log entry. Reject unsigned, wrong-secret and repeated events.
4. For logs: inspect attempt timeline, response status, duration, request
   and response previews, filtering and both export formats. Check no
   tokens, payment keys, cookies or provider secrets are revealed.

Do not perform live card charges, destructive changes, or event delivery to
customer destinations as part of automated development smoke tests.
