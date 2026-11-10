# Hookstride reliability and product gap audit — 2026-11-10

Source baseline: `main` at `877db64`. This audit includes the changes on
`fix/reliability-audit`; backend application changes are not a production
deployment. The independent monitor and isolated synthetic receiver have
been deployed separately as described below.
The repository's `AGENTS.md` security invariants and inbound release gate apply.

## Assessment against the original pros and cons

| Area | Current evidence | Remaining work |
| --- | --- | --- |
| Focused signed delivery | Durable ingestion, HMAC, retries, history, replay, quotas, DB leases and reconciliation are implemented and tested. | Run independent signed staging delivery and outage recovery acceptance. |
| Inbound routing | Provider signature adapters, event patterns, JSON equality selectors, trusted references and bounded fan-out exist. | Default OFF. Independent review, production WAF/egress verification and staging adversarial tests remain required. |
| Transformations | Optional envelope, raw JSON and bounded field projections with scalar constants exist; destination bearer/API-key credentials are encrypted. | These contracts share the inbound feature flag. No arbitrary transformation language or full gateway parity is established. |
| Multiple destinations | `/api/v1/events/fanout/` supports shared or per-destination events, atomic quota charging, isolation and idempotency. It is on `main`. | Verify independent receiver failures and retries in staging; source presence does not identify the deployed version. |
| Observability | Redacted attempt history, rolling delivery metrics, failure-alert outbox, independent monitor and bounded load-test tooling exist. This change adds current queue age/due/stale-lease measurements. | Sustained independent measurements, operational alert ownership, tail latency, capacity and backup-restore evidence remain open. |
| Prepaid GHS pricing | Free, Team time passes and Flex credits are represented in billing configuration and tests, without an automatic-renewal claim. | Verify live catalog overrides and payment/refund acceptance separately. This audit made no payment requests. |
| API, CLI and dashboard | All three exist. Backend and CLI tests pass. | Frontend visual/build validation was not repeated because this change does not edit frontend code. |
| Application control | Senders decide business truth; receivers authenticate and deduplicate before their own business logic. | Keep this responsibility explicit in integration documentation. |
| Self-hosting | Docker and Coolify operator deployment paths already exist. The implementation is not technically cloud-only. | A licensed, documented and supported public self-hosted edition is a separate product decision; private source access does not establish that offering. |
| Maturity, community, integrations | Provider adapters, example integrations and operational tooling exist. | Community size and product maturity are not fixed by a code patch. Publish tested integration recipes and real operational evidence before making comparative claims. |
| Complex enterprise pipelines | Bounded fan-out, projections and rules cover more than basic single-receiver delivery. | Arbitrary pipelines, enterprise SLOs, large-scale throughput and full Hookdeck equivalence are not established by these features. |

## Confirmed defects addressed

- **Retry body drift:** the original worker saved a delivery snapshot only if
  a contract existed and inbound was enabled. Adding/deleting a contract or
  disabling inbound could change a retry's signed body. All first leases now
  freeze a shape, including the default envelope; existing snapshots remain
  authoritative. Legacy attempted events without snapshots retain the envelope.
- **Authentication changes during retries:** required credentials may rotate
  within the same authentication mode. Deleting credentials or changing modes
  now fails the old event before any request instead of changing its scheme.
- **Error-response stream failure:** a failed body read could turn a permanent
  HTTP error into a retry and discard `Retry-After`. Status and headers are
  classified before diagnostic streaming. Interrupted 2xx responses retain
  the existing conservative retry behavior.
- **Unstorable JSON:** escaped lone surrogates and null characters could pass
  parsing and fail later in UTF-8 handling or PostgreSQL JSONB storage.
  Overflowed JSON numbers could become non-finite floats. Single ingestion,
  both fan-out shapes and verified inbound parsing now reject these before
  events, receipts or usage are recorded. Valid Unicode and literal escape
  text remain supported.
- **Unsendable event types:** non-ASCII and control characters could be
  accepted but fail when converted to HTTP headers, leaving repeated expired
  leases. Submission validates printable ASCII event types; legacy invalid
  records fail terminally before sending.
- **Admin secret disclosure:** the endpoint change page displayed the signing
  secret in a GET response. That field is now excluded from the admin form.
  This does not encrypt the underlying database column; see the open finding.

## Queue measurements

Both Project and Control delivery-metrics APIs now include an additive `queue`
object. Existing event/attempt reporting windows retain their meaning.

| Field | Meaning |
| --- | --- |
| `pending` | All current pending events in the authenticated project |
| `due_pending` | Pending with no scheduled time or a time at/before observation |
| `scheduled_pending` | Pending retries scheduled in the future |
| `delivering` | All current in-flight delivery records |
| `active_leases` | Delivering with an unexpired lease |
| `expired_leases` | Delivering with a missing or expired lease |
| `oldest_pending_age_seconds` | Time since acceptance of the oldest pending event |
| `oldest_due_wait_seconds` | Time since the oldest scheduled send became due, or acceptance for an unscheduled initial send |
| `oldest_expired_lease_age_seconds` | Time since the oldest lease expired, or acceptance when its lease time is missing |

The queue covers all current work, including events older than the chosen
1/7/30-day cohort. Empty ages are `null`. Measurements are read-only, contain
no destination URLs or payloads, and do not perform billing writes.
Each query is an operational observation, not a transactionally frozen history.

## Validation executed

- Python **3.14.6**, frozen dependency installation and `uv lock --check`.
- Original baseline: **514 tests and 110 subtests passed**.
- Updated full suite on SQLite: **527 passed, 3 explicitly skipped PostgreSQL
  concurrency tests, 141 subtests passed**.
- Updated full suite on an isolated PostgreSQL 17 database: **530 tests and
  141 subtests passed**, including simultaneous duplicate ingestion, concurrent
  fan-out at the exact quota and competing workers sharing one event.
- CLI: **80 tests passed**.
- Django checks, migration consistency, warning-free schema validation, Ruff
  and whitespace checks passed. No schema migration is introduced.
- Production image build succeeded with the environment's CA mounted into
  the two dependency-install steps of a temporary build-only Dockerfile.
  The unmodified Dockerfile first encountered this environment's TLS issuer
  error. The checked-in Dockerfile is unchanged; TLS verification stayed on.
- Container production-settings check passed. The built image migrated a
  disposable PostgreSQL database over TLS, ran Gunicorn, Redis, a gevent
  Celery worker and Beat, and returned `ready` and `operational`. No live
  database, existing Docker service or production setting was modified.

Additional monitoring/ramp changes have their own validation below; backend
counts above describe the earlier reliability-fix suite, before the four
new capacity guardrail tests.

## Public service observations

At **22:17 UTC on 2026-11-10**, curl returned HTTP 200 for the website,
`/health/` (`ok`), `/ready/` (`ready`) and `/status/` (`operational`).
At **22:18 UTC**, the repository's independent monitor recorded one successful
slot for all four checks from this Codex environment. An unmodified Python
urllib user agent received HTTP 403/error 1010; the actual monitor user agent
succeeded. Automated clients must be tested with the real edge configuration.

These are point-in-time public observations. No project API key, customer
payload, payment, test webhook, email or production setting was used or changed.
There is no synthetic receiver receipt or sustained uptime record in this audit.
One successful slot cannot establish a delivery SLA or historical availability.

## Continuous monitoring deployed

The user confirmed the connected Cloudflare account as an authorized target.
Two separate Workers were created; existing frontend Workers were not changed:

| Resource | Purpose |
| --- | --- |
| `hookstride-reliability-monitor.addochris993.workers.dev/report.json` | Continuous public health observations and incident history |
| `hookstride-staging-receiver.addochris993.workers.dev` | Owned disposable, HMAC-verifying synthetic receiver |

The monitor uses SQLite Durable Object persistence rather than D1, for which
the available token lacks permission. Cloudflare Cron and durable alarms run
every five minutes. Its first automatic observation at **22:35 UTC** recorded
all four services up. Historical percentages remain null below 95% coverage
of the whole chosen reporting window. Repeated calls cannot replace a slot.
The public report records scheduler lag, missing samples and explicit probe
placement context. No public API can create or rewrite observations.

The receiver stores only random test identifiers, attempts and verified receipt
metadata. Signing and receipt-read credentials are separate encrypted Worker
secrets. The project API key is used only by the staging test runner and was
not uploaded to either Worker. Real-runtime tests cover raw-body verification,
timestamp/header tampering, duplicate/conflicting IDs, 429/503 retry scenarios
and permanent failure. See `ops/reliability/cloudflare/README.md` for deployment,
retention, recovery and provider-independence limitations.

## Live staging acceptance and discovered blocker

The user supplied an isolated development-project key. Before any event was
sent, `/api/v1/project/` confirmed the exact authorized project UUID. Its own
PostgreSQL database is separate from production. A dedicated destination,
custom incoming source and matching route were created only in that project.

Live inbound results:

| Case | Observed response |
| --- | --- |
| Missing signature | 401 |
| Stale signed timestamp | 401 |
| Body changed after signing | 401 |
| Validly signed malformed JSON | 400 |
| Oversized body | 413 |
| Valid signed synthetic event | 200; routed once |
| Identical signed retry | 200; duplicate; original message ID |
| Same upstream ID with changed signed content | 409 |

**Delivery is blocked in the current staging deployment.** Both an outgoing
synthetic event and the incoming event's delivery remain pending with recorded
`ConnectError` attempts. Independently, a correctly signed direct self-test of
the receiver produced a durable, verified receipt. That self-test proves the
receiver works; it is not evidence that the Hookstride worker reached it.

The operator ran the committed egress smoke check, which timed out connecting
to `10.240.241.3:3128`. A follow-up process check identified that terminal as
the Gunicorn **API container**, rather than the Celery worker. The API's
networks do not establish worker reachability, so that timeout cannot diagnose
the worker's actual proxy path. Effective worker identity, Docker networks and
the running Squid listener must be checked next. There is not yet evidence to
attribute the real delivery errors to receiver, TLS, DNS or signature failure.

No capacity ramp was run against a broken delivery path. The new separate
`capacity_test.py` is bounded to 5000 synthetic events, 50 offered events/sec,
100 client threads and the exact verified staging project. It preserves the
original pilot tool's limits, stops after failed/pending stages and reports
HTTP admission failures separately. Live capacity evidence remains pending
repair of the staging proxy connection. No maximum throughput is claimed.

## Remaining security and release gates

1. **Confirmed: outbound signing secrets remain plaintext at rest.**
   `apps/webhooks/models.py:123` is an ordinary `CharField`; hiding it from
   the API/admin does not protect database backups or a read-only database
   compromise. Add authenticated encryption, a deployment-held key, a safe
   existing-data migration and tested rotation/recovery before claiming all
   webhook credentials are encrypted. This should be the next security change.
   Keep migration and deployment key provisioning together to avoid breaking
   existing receivers or losing access to their signing keys.
2. **Production egress isolation requires validation.** The Compose worker
   retains a default network for its external database in addition to the
   proxy network (`docker-compose.coolify.yml`, worker `networks`). The
   hardened proxy and explicit `trust_env=False` are valuable controls, but
   topology alone does not prove that direct worker egress is impossible.
   Demonstrate deny-by-default routing/firewall rules, DNS rebinding/private
   address denial and trusted client-IP/WAF handling before inbound activation.
3. **Independent signed staging delivery.** Provision a dedicated staging key
   and owned HTTPS receiver, then run the existing synthetic/load tools. Verify
   the receiver's durable HMAC-verified receipt, timeout/retry/replay dedupe,
   receiver outage recovery and partial broker publication. Do not use customer
   receivers or infer capacity from simulated responses.
4. **Operational evidence.** Run the independent monitor off the backend host
   with persistent storage, silence detection, owned incident escalation and
   tested backups. Gather latency/throughput/error evidence at agreed volumes.
5. **Product completion.** Define supported self-hosting terms, publish tested
   connector recipes and decide which additional routing/transform/telemetry
   capabilities merit a separate release. Community/ecosystem claims require
   real adoption data, not a feature checklist.

The audit fixes concrete delivery defects and improves diagnosis. It does not
close every product gap or approve public inbound rollout. Follow
`SECURITY_REVIEW_INBOUND.md` for the remaining independent acceptance gates.
