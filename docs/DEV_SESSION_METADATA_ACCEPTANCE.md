# Development browser session metadata acceptance

This is a dev-only operator commissioning and QA procedure, not a deployment or a change to live production. Account session metadata is advisory and never authorizes a session, changes MFA policy, or determines tenant identity.

## Before commissioning

- The browser's bounded `User-Agent` is forwarded during actual successful login requests so the backend can derive a coarse browser/OS hint. It is not authenticated hardware identity; unsupported or unavailable agents are shown as unknown.
- The public client IP is shown only when the configured frontend Worker observed it at its canonical HTTPS origin and sent a fresh exact-body HMAC bound to the newly issued bearer digest. The backend independently rejects nonpublic/reserved addresses and does not expose API peer addresses (which can be Docker/Worker intermediaries). Local servers, Worker subrequests and missing/invalid edge data remain unknown.
- No X-Forwarded-For or X-Real-IP supplied by the client is trusted by the BFF. See [Cloudflare HTTP headers](https://developers.cloudflare.com/fundamentals/reference/http-headers/) for Worker-subrequest and visitor-IP trust semantics. Direct frontend edge metadata must never be used as a security decision.
- This records only a fresh login (or a new token issued during MFA settings), not historic browser/IP data. Older rows remain honest unknowns. Revocation and existing retention rules still clear metadata.

## Commission the development pair

Only after the reviewed backend and frontend changes are available in the development branches:

1. Generate one new independent random secret of at least 32 characters in a trusted password manager or terminal. Never place it in chat, Git, a `NEXT_PUBLIC_*` variable, logs, or a screenshot. Do not reuse the app session cookie key, Django secret, or probe credentials.
2. In the **development** Coolify Django API environment, set `HOOKSTRIDE_LOGIN_METADATA_SECRET` to that value as a private runtime variable. Both staging Compose manifests forward it optionally. Redeploy the development API and verify its health. Do not change production Compose or production credentials.
3. In the **hookstride-dev** Cloudflare Worker (not `webhook-reliability-api`), configure the same value as encrypted runtime secret `HOOKSTRIDE_LOGIN_METADATA_SECRET`. No workspace, plan, feature, or Git build toggle is needed. The optional encrypted runtime binding is preserved by the pinned Cloudflare deployment CLI when `frontend-dev` redeploys (see [Cloudflare secret retention fix](https://github.com/cloudflare/cf/pull/126)). Ensure the Worker version contains the matched secret and the dev API has loaded its matching key. Do not configure it as a public or build-time variable.
4. Confirm the development API uses `https://api-dev.hookstride.com` and the dev Worker is `https://hookstride-dev.quarjoba.workers.dev`. The Worker configuration itself installs the `HOOKSTRIDE_LOGIN_METADATA_EDGE=cloudflare` trust marker. Do not set this marker on a generic local server or proxy.

If the secret is absent/mismatched, the login still succeeds; IP is unknown rather than guessed. The device hint remains best-effort through the observed request UA. If decommissioning this attestation, explicitly remove the paired dev runtime secret through the normal operator process and redeploy the affected dev components. This is infrastructure commissioning once per matching environment, not a feature switch per customer.

## Test with a separate disposable account/session

Sign in afresh from a normal browser (email, and required MFA if applicable). On Account Settings → Active Login Sessions, in both Production and Testing modes of the **dev** dashboard, the current session shows the same observed browser/OS label and public IP if one is available. It must not display Docker/private IPs or invent hardware model/location. Compare your own IP privately; do not share it in issue comments or CI logs. Try Safari/Chrome mobile if available. Google login remains disabled on the development Worker; its BFF path is covered by fixture/hosted validation. SAML uses its own fresh scoped token and keeps global account/session operations denied. A missing or blocked visitor header must show unknown, not a fallback forwarded header. Do not revoke, rotate or change another real account's session for this acceptance.
