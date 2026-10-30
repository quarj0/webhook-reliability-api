# Inbound gateway security review checklist

**Release status: default-off feature branch. Do not enable for public tenants
until an independent code review and staging security validation have passed.**

The public ingress URL is an exposed attack surface. Threats include forged
provider notifications, unauthorized fan-out, cross-tenant access, credential
theft, replay and duplicate billing, denial of service, downstream SSRF,
DNS rebinding, data leakage through logs, and event injection after compromise.

## Implemented controls for reviewer verification

- Provider signatures are computed over the **raw body** and compared in
  constant time. Provider adapters are explicit; there is no unsigned bypass.
- Custom HMAC and Stripe verify timestamp freshness (five minutes); other
  provider formats are verified according to their respective native scheme.
- Routing uses only authenticated body fields or references pre-registered by
  the project. GitHub event type headers are ignored for security-sensitive
  routing because they are not signed.
- User/API access to source, route, and binding operations is project-scoped.
  Dashboard forms require logged-in users, CSRF, and a write-capable role.
- Source signing secrets are encrypted using AES-256-GCM with a dedicated,
  source-bound additional authenticated data field. They are never returned
  by list or detail views. The one-time custom secret is shown on creation.
- Replay receipts are unique on source + trusted external event ID, and are
  committed in the same transaction as quota usage and outbound event records.
  Signed body changes under the same ID produce a 409 conflict.
- Payloads are pruned separately from replay receipts; receipts are retained
  for a longer, configurable period (default 365 days) and then pruned.
- Per-source/IP and global IP throttles, maximum 256 KiB request bodies,
  bounded fan-out, and project quotas limit some resource-exhaustion risks.
- The existing outbound worker rejects private destinations; public ingress
  activation in production additionally requires a configured explicit
  outbound proxy (but see mandatory network validation below).
- Feature flag defaults to OFF in application settings and Compose.

## Mandatory external validation before launch

1. **Dependency integrity:** regenerate/verify `uv.lock` with the project
   Python 3.14.6 version; ensure the cryptography wheel and hash match the
   trusted release; run `uv lock --check` and `uv sync --frozen`.
2. **Complete tests:** Django system check, migration consistency, full pytest
   suite, lint, Docker build, and an isolated Postgres migration + rollback
   check. GitHub Actions minutes may be exhausted; run locally on the user's
   machine instead.
3. **Independent review:** inspect serializers for tenant bypass, Django
   permissions for POST/PATCH/DELETE, provider signing behavior, replay
   concurrency, key encryption and rotation, and Celery idempotency.
4. **Network policy:** provide a production egress proxy/firewall that actively
   blocks private/loopback/link-local IPv4 & IPv6, metadata hosts, DNS
   rebinding and redirects. Merely setting `WEBHOOK_EGRESS_PROXY` is NOT
   sufficient proof. Test with controlled DNS and a blocked 169.254.169.254
   destination; retain an egress deny-by-default policy for workers.
5. **Edge protection:** put the ingress route behind a WAF and request-rate
   controls, and verify `REMOTE_ADDR` reflects the trusted client identity.
   Do not trust arbitrary forwarded-IP headers. A shared reverse proxy IP
   can cause unfair throttling without configured trusted-proxy handling.
6. **Credential ops:** secret encryption key stored outside DB/registry, backup
   and recovery documented, KMS/vault rotation design established. Review
   how encrypted provider secrets appear in DB backups, errors, monitoring
   and admin views. Rotate secrets after any suspected compromise.
7. **Staging adversarial tests:** malformed content type and JSON, oversized
   payload, invalid HMAC, stale timestamp, tampered body, duplicate ID with
   different content, concurrent identical requests, quota exhaustion,
   cross-tenant bindings, endpoint SSRF, webhook timeouts and 5xx retries,
   provider redelivery, partial broker outages, and log redaction.
8. **Data retention and privacy:** validate payload pruning and receipt expiry
   for pending, failed, and completed deliveries; avoid transmitting identity
   and medical personal data to arbitrary receivers.
9. **SLOs and costs:** load test thousands of distinct and duplicate events,
   fan-out 25, queue depth and database connection capacity. Define monitoring
   and alerting for failed deliveries, attempts, unusual signature failures,
   throttling and disk growth.
10. **Business verification:** gateway signatures prove sender authenticity,
    not payment success/amount/currency/ownership. Customer receivers must
    validate business data independently and implement idempotent handlers.

Do not merge or flip `WEBHOOK_INGRESS_ENABLED=1` solely because the code
looks correct. Record outcomes of the review and staging exercises in the PR.
