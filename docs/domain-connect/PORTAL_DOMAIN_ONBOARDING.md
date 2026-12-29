# Customer Portal domain setup: ownership, DNS automation and traffic

**Review-only template and implementation design; no provider is commissioned by this change.**

## Current product contract

A paid workspace may use one custom subdomain when current Team/Custom entitlement or a paid Flex domain term permits it. The authorized production project owner/admin saves the normalized hostname; the backend generates a unique UUID challenge, changes it when the hostname changes, and verifies an exact TXT record:

- Type: TXT
- Name: `_hookstride-portal.<saved-hostname>` (fully qualified record name)
- Value: `hookstride-portal=<current UUID>`
- TTL: DNS provider's default/Auto is acceptable; the verifier does not require a TTL.

The verifier rejects proofs reached through a CNAME and expires positive ownership observations after 30 days. DNS verification is not hosting or TLS readiness. Existing merchant-managed proxy mode requires the customer to configure HTTPS for only `/portal`, `/customer-webhooks.js` and `/api/customer-portal` on their own host, with no cookies forwarded or dashboard paths exposed. Hosted Hookstride links remain the default. No CNAME is prescribed by this contract.

## Cloudflare Domain Connect: automatically publish ownership TXT only

Source: [Cloudflare Domain Connect](https://developers.cloudflare.com/dns/reference/domain-connect/) and [Domain Connect specification](https://github.com/Domain-Connect/spec/blob/master/Domain%20Connect%20Spec%20Draft.adoc).

The adjacent JSON file is a **draft for submission**, not a published/approved template. It changes one TXT record only, so Cloudflare proxy settings do not apply. Its 3600-second TTL is a best-effort DNS preference, not a verification requirement. An apply with `domain=example.com`, `host=hooks` and a Hookstride challenge UUID yields exactly `_hookstride-portal.hooks.example.com`; for `team.hooks.example.com`, host is `team.hooks`. A delegated zone must be discovered precisely; do not assume the public-suffix registrable root is authoritative.

### Owner-controlled onboarding (not performed)

1. Review the template. Run the official Domain Connect linter with Cloudflare rules and submit the named file to the [template repository](https://github.com/Domain-Connect/Templates), subject to its reviewer requirements and provider registration. Validate record expansion on an isolated domain before approval.
2. Approve and provision a dedicated RSA signing key using the provider's supported RS256 format; keep the private key in a restricted server-only secret store, never in Git or a browser. Publish only the public-key TXT records at an approved versioned label under `hookstride.com`; use the Domain Connect public-key debug tool. No keys or DNS records have been created in this change.
3. After upstream template review and merge, obtain Cloudflare onboarding approval. Email draft (do not send until owner-approved):

   Subject: Hookstride Customer Portal ownership Domain Connect template onboarding

   Hello Cloudflare Domain Connect team, we would like to onboard the Hookstride portal ownership TXT template. It publishes one ownership challenge and does not configure A, AAAA or CNAME records. The approved template URL is [insert merged template URL], public key TXT name(s) are [insert approved names], and our logo is [attach SVG after review]. No proxy status applies. Please confirm the expected discovery endpoint, provider ID, synchronous apply origin and test-account onboarding steps. Thanks, Hookstride.

   Send to domain-connect@cloudflare.com only after the public template and key publication are approved; test-account ID may be supplied separately.

### Proposed server-side handoff and callback

- Use the existing `PortalAdmin` exact workspace/project owner/admin authority (active paid domain entitlement, unrevoked dashboard session, MFA and scoped SAML as applicable), revalidated inside the mutation transaction. No customer Cloudflare API token or password is requested or stored.
- Start via same-origin authenticated POST. From the saved normalized hostname and current challenge only, discover the exact authoritative DNS zone; perform bounded DNS TXT discovery on its `_domainconnect` record. Reject missing, ambiguous, untrusted, delegated inconsistencies. Resolve and query only the independently onboarded Cloudflare discovery origin with verified TLS, no redirects, bounded time/body, no arbitrary DNS-supplied URLs, no private-network requests. Require the expected `providerId`, zone settings/host and exact preapproved HTTPS API/apply base (canonical origin, port and path) and current support for `hookstride.com/portal-ownership` via template query. Until these values are independently confirmed, do not offer a fabricated automatic button.
- Derive `domain` = actual zone and `host` = relative hostname such that exact canonical concatenation equals the saved portal hostname. Prefer nonempty host; a delegated portal zone with no relative host falls back to manual setup until separately supported. Generate a one-time random callback nonce and store its digest, current project/workspace, exact authenticated session/user, hostname/challenge, expiration (at most ten minutes and session expiry) and unused state. Recheck scope and current saved values under lock after discovery before staging.
- Construct fixed approved Cloudflare apply path `/v2/domainTemplates/providers/hookstride.com/services/portal-ownership/apply` under the onboarded allowlisted origin. Percent-encode the exact ordered non-key parameters `domain`, `host`, `challenge` and a fixed **configured Hookstride dashboard origin** return URI containing only the nonce. Sign the actual encoded query bytes using the approved RSA/SHA-256 method; exclude `key` and `sig` from signed bytes per specification. Append `key` (approved public-key TXT label) and then URL-encoded base64 `sig` **last**. Cloudflare does not honor the separate `state` parameter; do not rely on it. The provider consent UI must show the record and the customer confirms there.
- Return navigation is not proof. Do not mutate upon callback GET: render neutral return page; authenticated same-origin POST revalidates exact nonce/session/authority/hostname/challenge, expiration, entitlement, and atomically consumes nonce after successful independent exact DNS TXT observation; cancellation, wrong workspace, replays, or timeout must leave prior state unchanged. No open redirects, no client-supplied return URLs, no session token/portal guest token in URL, no credentials in logs. Manual verification remains available independently.
- Commission only after the template is actually listed/accessible for the supported provider and key/TLS/protocol receipt is proven; use operational readiness, not a workspace pilot or paid feature toggle. Test redirects/SSRF, provider errors, DNS propagation, nonce expiry/revocation/idempotency, linked session changes, cross-tenant and cross-project denials, and exact proof matching. No DNS provider writes or callbacks are attempted here.

## Separate fully hosted vanity domain (future Cloudflare for SaaS)

No Cloudflare Custom Hostname service, commissioned target, edge certificate provisioner or tenant-specific host router was found in the current backend/frontend/deployment tree. To provide true automatic hosted vanity domains, commission [Cloudflare for SaaS](https://developers.cloudflare.com/cloudflare-for-platforms/cloudflare-for-saas/start/getting-started/) with its [Workers fallback origin](https://developers.cloudflare.com/cloudflare-for-platforms/cloudflare-for-saas/start/advanced-settings/worker-as-origin/) if approved.

- Approve account/zone, cost envelope and least-privilege service-side custom-hostname API credential. Provision the exact fallback/target DNS and portal-only Worker routing. Confirm origin reachability and no cookie-bearing dashboard paths, and fail closed for unknown/expired or suspended hostnames. Never forward dashboard/session cookies; exact tenant host binding and portal token must agree.
- Create a globally exclusive normalized hostname claim with transaction/fencing and durable provider object ID; prevent cross-workspace takeover, duplicate host mapping and stale provider responses. Limit to one current eligible host per workspace. Provision only after current ownership/entitlement; use restricted typed create/read/update/delete custom-hostname API, redacted logs, retry/dedupe, safe reconciliation and rollback. No provider API secret or returned credential in browsers.
- Return only actual provider-generated ownership and certificate/DCV records and actual commissioned CNAME target with per-record names/types/values. Never guess a CNAME or TLS proof. Create a separate reviewed Domain Connect template for actual traffic records only once the stable routing target and certificate validation strategy are commissioned; do not alter ownership-only template to route traffic unexpectedly.
- Expose distinct states for ownership, DNS target, certificate and route readiness. Require provider hostname and certificate status both `active` plus independent DNS target, correct hostname/SNI trusted TLS and portal-only route checks (public bounded DNS and pinned egress; no untrusted redirects; no private-network HTTP). Verify scoped host/router identity, not merely any TLS response, and only then expose a hosted vanity link. Keep normal Hookstride URLs during propagation/failure. Renew automatically with bounded observations; suspend on expiry/downgrade/revocation and promptly unbind provider host and stale routes. Test hostile domain re-registration, CNAME flattening, delegated authority, retries and cross-tenant isolation against approved disposable fixture.

References: [Cloudflare custom hostname readiness](https://developers.cloudflare.com/cloudflare-for-platforms/cloudflare-for-saas/start/common-api-calls/) and [hostname validation](https://developers.cloudflare.com/cloudflare-for-platforms/cloudflare-for-saas/domain-support/hostname-validation/). These are design prerequisites, not verified live capabilities.
