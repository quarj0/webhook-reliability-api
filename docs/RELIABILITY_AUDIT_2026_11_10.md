# Hookstride reliability and product gap audit — 2026-11-10

Source baseline: `main` at `877db64`. This audit includes the changes on
`fix/reliability-audit`; backend application changes are not a production
deployment. The independent monitor and isolated synthetic receiver have
been deployed separately as described below.
The repository's `AGENTS.md` security invariants and inbound release gate apply.

## Assessment against the original pros and cons

| Area | Current evidence | Remaining work |
| --- | --- | --- |
| Focused signed delivery | Durable ingestion, HMAC, retries, history, replay, quotas, DB leases and reconciliation are implemented and tested. | Signed staging delivery, transient retry recovery and permanent rejection passed; public rollout still needs independent review. |
| Inbound routing | Provider signature adapters, event patterns, JSON equality selectors, trusted references and bounded fan-out exist. | Default OFF. Independent review, production WAF/egress verification and staging adversarial tests remain required. |
| Transformations | Optional envelope, raw JSON and bounded field projections with scalar constants exist; destination bearer/API-key credentials are encrypted. | These contracts share the inbound feature flag. No arbitrary transformation language or full gateway parity is established. |
| Multiple destinations | `/api/v1/events/fanout/` supports shared or per-destination events, atomic quota charging, isolation and idempotency. It is on `main`. | Verify independent receiver failures and retries in staging; source presence does not identify the deployed version. |
| Observability | Redacted attempt history, rolling delivery metrics, failure-alert outbox, independent monitor and bounded load-test tooling exist. This change adds current queue age/due/stale-lease measurements. | Sustained independent measurements, operational alert ownership, tail latency, capacity and backup-restore evidence remain open. |
| Prepaid GHS pricing | Free, Team time passes and Flex credits are represented in billing configuration and tests, without an automatic-renewal claim. | Verify live catalog overrides and payment/refund acceptance separately. This audit made no payment requests. |
| API, CLI and dashboard | All three exist. Backend and CLI tests pass. | Production build and two complete browser integration tests passed; fixed a destination-form navigation race in the test. |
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
- Updated full suite on SQLite: **540 passed, 3 explicitly skipped PostgreSQL
  concurrency tests, 147 subtests passed**.
- Updated full suite on an isolated PostgreSQL 17 database: **543 tests and
  147 subtests passed**, including simultaneous duplicate ingestion, concurrent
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

- Monitor, receiver and off-host runner: **12 tests passed**, including real
  workerd/SQLite runtime, authentication, target/budget checks and evidence reuse.
- Staging worker startup gate rejected an externally routed real container
  and allowed an internal-only container. The deployment hook refused a
  production-mode fixture, then removed only the external link from an owned
  staging fixture and invoked its smoke fixture. The actual staging Internet
  smoke check was separately executed by the operator.
- Frontend production build passed; **two browser integration tests passed**
  through real Next.js and Django login, MFA, project, destination and inbound
  workflows. Navigation now settles before filling the destination form.

## Public service observations

At **22:17 UTC on 2026-11-10**, curl returned HTTP 200 for the website,
`/health/` (`ok`), `/ready/` (`ready`) and `/status/` (`operational`).
At **22:18 UTC**, the repository's independent monitor recorded one successful
slot for all four checks from this Codex environment. An unmodified Python
urllib user agent received HTTP 403/error 1010; the actual monitor user agent
succeeded. Automated clients must be tested with the real edge configuration.

These are point-in-time public observations. No project API key, customer
payload, payment, test webhook, email or production setting was used or changed.
Later isolated staging tests below include verified receipts. Neither a point
check nor the newly collected monitoring history establishes a delivery SLA.

## Continuous monitoring deployed

The user confirmed the connected Cloudflare account as an authorized target.
Separate Workers were created; existing frontend Workers were not changed:

| Resource | Purpose |
| --- | --- |
| `hookstride-reliability-monitor.addochris993.workers.dev/report.json` | Continuous public health observations and incident history |
| `hookstride-staging-receiver.addochris993.workers.dev` | Owned disposable, HMAC-verifying synthetic receiver |
| `hookstride-staging-capacity-runner.addochris993.workers.dev` | Authenticated, finite isolated staging burst runner |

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
not stored in any Worker configuration. The optional off-host runner receives
it transiently over TLS for an authorized run and saves only timing/results.
Real-runtime tests cover raw-body verification,
timestamp/header tampering, duplicate/conflicting IDs, 429/503 retry scenarios
and permanent failure. See `ops/reliability/cloudflare/README.md` for deployment,
retention, recovery and provider-independence limitations.

## Live staging acceptance, repair and capacity evidence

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

### Staging network failure repaired

The real worker, rather than the API container initially used for diagnostics,
was attached to Coolify's additional externally routed resource network.
`egress-proxy` resolved to that network's address, while Squid listened only
on `10.240.241.3`. This caused `ConnectError` and also allowed direct Internet
bypass. The operator detached only that staging worker's extra network and
restarted it. All runtime smoke checks then passed: private/metadata targets,
plain HTTP and non-443 HTTPS were denied; public HTTPS through Squid worked;
direct worker Internet access was blocked. A fresh outgoing synthetic received
a durable, HMAC-verified receipt.

This change pins the staging proxy URL to its isolated address, adds a
fail-closed worker startup route check and supplies a narrowly scoped Coolify
deployment hook. The persistent custom start command has now been saved and deployed in the
staging resource with PRs #235/#236. The initial manual runtime repair alone
would not survive Coolify's network regeneration.
See `deploy-api-dev-coolify.md`. Production Compose was not changed.

### Functional acceptance after repair

| Live case | Observed result |
| --- | --- |
| Signed inbound event | Routed once; one attempt; durable verified receipt |
| Identical inbound retry | Same message; no extra delivery or charge |
| Receiver 503 + Retry-After | Second attempt 200; verified receipt; two receiver attempts |
| Receiver 429 + Retry-After | Second attempt 200; verified receipt; two receiver attempts |
| Receiver permanent 400 | Failed terminally after one attempt; no success receipt |
| Manual replay of terminal 400 | New event with correct parent; one new 400 attempt; terminal failure preserved |

Usage increased by exactly four for three unique outgoing events plus one
unique inbound event and its duplicate. Replay is a separate accepted event.
This proves live staging behavior for these cases; it does not exercise every
provider, WAF rule, destination, outage duration or production deployment.
At the initial reconciliation, one earlier event was still pending on its
pre-repair retry schedule; it is not counted as a terminal loss or a fresh success.

### Capacity measured, including acknowledgement reconciliation

All tests used the exact isolated project and owned receiver. No quota limits,
payment/top-up operations, production data or server throttles were changed.
Synthetic events consumed the existing staging allowance. The local
ramp is capped at 5000 events, 50 offered/sec and 100 threads. The independent
Cloudflare runner is capped at 400 events per invocation with a fixed target,
bounded platform subrequests and transient credentials.

| Runner / workload | Submission target | Verified | Elapsed including drain | Actual confirmed/sec | Confirmation p95 |
| --- | --- | --- | --- | --- | --- |
| Codex, 60 events | 1/sec | 60/60 | 61.440s | 0.977 | 2.543s |
| Codex, 300 events | 5/sec | 300/300 | 62.559s | 4.795 | 2.589s |
| Codex, 1200 events | 20/sec | 1200/1200 | 161.051s | 7.451 | 9.211s |
| Codex keepalive, 300 events | 20/sec | 300/300 | 44.001s | 6.818 | 9.275s |
| Independent Cloudflare, 100 events | 20/sec | 100/100 | 16.278s | 6.143 | 6.709s |
| Independent Cloudflare, 400 events | 20/sec | 400/400 | 51.145s | 7.821 | 17.595s |

The independent 400-event run had no HTTP admission failures or classified
runner errors. Admission p50 was 9.706s and p95 14.175s. Confirmation includes
receipt polling and is **not** exact worker queue latency. These finite tests
demonstrate successful delivery at the observed rates; they do **not** establish
20 or 50 sustained events/sec, a maximum capacity or an SLA. Higher pressure
was stopped because admission latency already approached the runner timeout.
A later diagnostic found that the early batch schedule could catch up in bursts;
its offered target was not a guaranteed smooth ceiling. Preserve the counts,
but do not use that latency/rate to infer a backend maximum. See the paced
follow-up below.
Resource/DB profiling is needed before choosing worker or database tuning.
The operator found no configured CPU/memory caps and low utilization in a
post-run snapshot; that idle observation does not exclude load-time contention.

The initial 3000-event, 50/sec-ceiling attempt received only 120 acceptance
acknowledgements, 1207 HTTP 503 responses and 1673 acknowledgement/network
failures. Its original report incorrectly labeled the latter as delivery
failures. Post-run reconciliation found **3356 ingested backend events, 3355
delivered, zero terminal failures and one old pending event**. The receiver
held **3356 verified receipts including one direct receiver self-test**. Thus
1793 events from that high stage were actually stored and delivered: the 120
acknowledged events plus 1673 whose acknowledgements were lost. The 503s
remain admission failures with unproven origin. The operator's matching API
log filter found no Gunicorn timeouts, errors or 503 entries. Do not label
those requests as proven accepted-event loss or established API capacity.

The tooling now distinguishes HTTP admission rejection, ambiguous acceptance,
verified receipt recovery and pending delivery. An initial off-host diagnostic
was also inconclusive under its larger per-batch subrequest workload; it is
excluded from successful capacity claims. Smaller batches and longer bounded
receipt polling produced the successful independent runs above.

## Follow-up — 2026-11-11, 07:14 UTC / Accra

The independent monitor now reports **104 observed slots per service**, with
all four currently up and no recorded incidents. Its first automatic slot was
22:35 UTC on November 10; the latest was 07:10 UTC on November 11. Availability
percentages remain withheld because coverage of the full reporting window is
still insufficient. Health samples are not continuously signed canary receipts.

The old pre-repair event delivered at **23:49:46 UTC on November 10** on its
fifth attempt, without rewriting its retry schedule. Staging reconciliation
now shows **4303 total, 4300 delivered, 3 deliberately rejected, zero pending**.
The intentional 400 cases explain the three terminal failures; there is no
remaining backlog in this observation.

The operator measured three in-process Django submissions: HTTP 201 in
**2.183s, 0.047s and 0.089s**. These bypass public networking and Gunicorn,
while exercising persistence and broker publication. Warm application
acceptance is fast at low concurrency. This does not locate the tail-latency
bottleneck under load; compare concurrent requests through local Gunicorn
before changing concurrency or making a higher throughput claim.

A further warm loopback HTTP diagnostic exercised the real Gunicorn API with
four clients. All eight warm-up and twenty measured events returned 201. The
measured burst completed in **0.422s (47.353 acceptances/sec), p95 106ms**.
This is a short acceptance burst, not sustained signed delivery. It also
omitted the external runner's idempotency header, so the workloads are not
identical. No backend concurrency settings were changed based on it.

The external runner now uses a per-run global pacing gate and at most six
active batches. A real-runtime regression delays two batches and proves they
cannot catch up in a burst. The paced **100-event pilot** verified every
receipt, with API admission p95 **648ms**. The paced **400-event validation**
then verified **400/400 receipts**, with zero HTTP admission failures and zero
classified runner errors. It took **59.081s including generation/polling/drain**
(**6.770 verified/sec**); API admission p50 was **278ms**, p95 **939ms**, and
receipt-confirmation p95 **4.001s**. The target was 10/sec; runner/storage/polling
limits are included. Neither 10 nor 47 sustained end-to-end events/sec has
been established. An intermediate overloaded-runner attempt is excluded from
capacity claims; its acknowledgement timeouts are not treated as event loss.

On the combined staging tree, **599 PostgreSQL tests and 178 subtests passed**
with one CLI-dependent test initially skipped. Installing the current staging
CLI allowed all **four real loopback/local-forwarding tests to pass**, including
that skipped test; **121 staging CLI tests passed**. The combined frontend
production build and remote full browser integration check also passed.

All five workflows passed for commit `d326a5a`: backend CI, isolated API/Compose
checks, frontend CI, full Django/Next.js integration, and Worker runtime/bundle
checks. The aggregate follow-up is in
`ops/reliability/evidence/staging-2026-11-11.json`. The persistent Coolify start
hook and backend source promotion are still pending deployment.

## Staging deployment verified — 2026-11-11

PR #235 promoted the changes onto the current `backend-dev` feature set. A
final combined Docker lifecycle test caught an endpoint-teardown race: the
startup guard exits quickly, so detaching a network during automatic restart
fails even with `--force`. PR #236 fixes this by stopping the selected staging
worker before forced detachment and starting it afterwards. The real Docker
restart-loop test passed, and the rootless CI job now tests that entire
sequence through its real Squid smoke check. Both PRs are merged into
`backend-dev`; expected deployment revision is `2eb049e`. Production `main`
has not been promoted by this work.

The operator saved the exact Coolify custom start command and reported the
deployment **PASSED**. Independent live probes then confirmed the new API's
queue schema and the following behavior:

- NUL strings/keys, a lone surrogate, overflowing JSON numbers and non-ASCII
  header event types returned **400**, with **zero ingested-event charges**.
- An endpoint initially had **no delivery contract**. After its first **503**,
  its format was changed to raw JSON while the event was still pending after
  one attempt. Its second request retained the original envelope and produced
  a durable **HMAC-verified 200 receipt**. The endpoint format was restored.
- A correctly signed inbound overflowing-number body returned **400** before
  charging. A valid signed incoming event delivered; its duplicate returned
  the original message and the pair consumed **one** event unit.
- Final queue measurements after the load test: **zero pending, in flight or
  expired leases**. The three terminal failures in the project are deliberate
  synthetic permanent-rejection cases.

The **post-deployment** external test verified **400/400 signed receipts**, with
no HTTP admission failures or classified runner errors. Its 10/sec target
completed in **71.504s including generation/polling/drain**: **5.594 confirmed
receipts/sec**. API admission p50 was **990ms**, p95 **3.879s**; receipt-confirmation
p95 was **6.903s**. This is the deployed-revision measurement. The earlier 939ms
API p95 is a prior observation, not the final deployed result. Different
workloads, runner limits and shared-host activity prevent attribution of that
variation to one code change or a maximum-capacity claim. Sustained high-volume
commitments still need controlled profiling and longer soak tests.

The final combined staging suite passed **601 PostgreSQL tests and 178
subtests**; all four real local-forwarding tests and 121 CLI tests also passed.
Frontend build/browser, backend CI and the final backend Docker/egress job
passed. Public monitoring had **118 observations per service**, latest
**08:20 UTC/Accra**, all four currently up, with no recorded incidents.
Availability percentages remain withheld pending sufficient window coverage.
Aggregate deployed evidence: `ops/reliability/evidence/staging-deployed-2026-11-11.json`.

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
3. **Broader acceptance.** Staging promotion, the persistent isolation hook
   and post-deployment signed delivery are verified. Live HMAC receipt, 429/503
   recovery, terminal failure, replay linkage and inbound duplicate charging
   have passed. Provider-specific edge cases, extended receiver outage recovery,
   WAF/trusted-client-IP checks and live partial broker failure remain open.
4. **Operational evidence.** The independent monitor is running off-host with
   persistent observations. Continue gathering history; availability is withheld
   until coverage is sufficient. Add second-provider silence detection, owned
   escalation, tested backups and longer capacity/soak workloads after profiling.
   The monitor's pipeline health check is not a continuously signed canary.
5. **Product completion.** Define supported self-hosting terms, publish tested
   connector recipes and decide which additional routing/transform/telemetry
   capabilities merit a separate release. Community/ecosystem claims require
   real adoption data, not a feature checklist.

The audit fixes concrete delivery defects and improves diagnosis. It does not
close every product gap or approve public inbound rollout. Follow
`SECURITY_REVIEW_INBOUND.md` for the remaining independent acceptance gates.
