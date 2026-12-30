# Login-session metadata

The existing dashboard session card uses the account-wide Control API sessions.
Login credentials retain their original expiry and authorization rules. Session
metadata is informational and never establishes possession of a device, MFA,
tenant membership or permission.

- Direct login: Django records its effective API peer IP after the existing
  trusted-proxy middleware, with provenance `api_peer`. It can be a proxy
  rather than the user's browser. No untrusted forwarding header is read.
- Browser login: Cloudflare frontend records its edge-observed visitor IP
  and the browser's user-agent. It sends a short-lived HMAC attestation
  bound to the newly issued bearer digest and exact JSON body. The backend
  accepts at most one attestation within five minutes of token issuance.
  Invalid or missing metadata does not block login. If the frontend cannot
  establish the visitor IP, send null; never substitute the Worker IP.
- Device labels are coarse hints derived from the self-reported user-agent.
  Do not promise a unique device, verified browser, city, GPS location or
  hardware identifier. Do not retain the raw user-agent.
- Return metadata only in the authenticated user's active session list.
  It is never used in rate limiting or authentication. Revoke clears the
  fields; a bounded 15-minute task clears expired and bulk-revoked metadata
  without removing credential history. Legacy sessions are not backfilled.

## Deployment

Generate a dedicated random 32+ character key independently for each
deployment environment. Store it as `HOOKSTRIDE_LOGIN_METADATA_SECRET` in
the matching Cloudflare Worker runtime secret and Django API/Celery Compose
secret. Do not reuse the frontend cookie key or Django secret. Never log or
commit the key. Metadata attestation rejects requests when it is absent;
existing logins and direct API metadata continue working normally.

Apply the additive Django migration before running the new API. Verify
Cloudflare's actual ingress header contract on the intended hostname and
the signed transfer with two independent clients. Do not trust arbitrary
X-Forwarded-For or CF-Connecting-IP headers on the public Django API.
Verify direct API spoofing rejection, browser IP provenance, legacy null
fields, logout/revocation, periodic erasure and no authorization change.
Do not promote to production before staging acceptance.
