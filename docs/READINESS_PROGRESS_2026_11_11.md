# Reliability, billing display and dashboard progress — 2026-11-11

For the later production promotion, public CLI release and outstanding private
acceptance, see [12 November progress](PRODUCTION_LAUNCH_PROGRESS_2026_11_12.md).

Inbound remains disabled by default. This change prepares further gates;
it does not establish an SLA, sustained maximum capacity or completed launch.

## Implemented and deployed to staging

- Destination HMAC keys use row/project-bound AES-256-GCM wrapping, a versioned
  deployment keyring, explicit scoped backfill/rotation and a guarded rollback.
  Missing keys pause sending without consuming a receiver attempt; queue
  metrics expose blocked credentials. Staging now uses encrypted writes and
  strict reads: the operator confirmed two encrypted destinations, zero legacy
  or invalid rows, and removal of the unused rollout probe. The original
  receiver HMAC keys still verify after backfill. The keyring remains private.
- Opt-in trusted-proxy chain resolution ignores untrusted forwarded headers.
  Actual edge topology/WAF checks remain required before configuring trust.
- Ghana sees GHS, euro-area visitors EUR, other/unknown locations USD. Users
  can override the display currency. USD/EUR values are dated estimates from
  a bounded free public rate feed, with exact settlement amounts alongside.
  Missing/stale/invalid rates fall back to exact GHS. Existing payment and
  refund history retain their actual currency. Checkout still submits only the
  plan code and confirms the exact settlement amount; bank rates/fees can differ.
- The project overview shows current queue counts, oldest ready wait,
  interrupted attempts, recovered deliveries and terminal results. Failed live
  refreshes preserve the last snapshot and explicitly mark updates unavailable.
  Delivery success is distinguished from service uptime.
- Support prepares permitted project, destination, routing, delivery, team and
  failure-alert actions with preview and explicit confirmation. Billing facts
  are read-only, credential metadata is masked, and confirmation rechecks the
  user's role. Stored signing credentials are used only inside normal delivery.
  The CLI 0.3.2 candidate adds the same confirmation protocol, queue metrics,
  pipeline readiness and bounded redacted JSON export; public PyPI is still 0.3.1.
- Long names/URLs wrap inside workspace tracks and sidebar identity; tablet
  public navigation wraps. Shared Django/React workspace styles stay synced.
  Currency controls and queue health remain usable at 320–1440px, both themes.
- Production frontend source configuration retains the existing monitor report
  binding; production deployment is a separate action. Dev is not labeled with
  production availability history.

## Already deployed monitoring endpoints

- `https://hookstride-reliability-monitor.addochris993.workers.dev/fresh`
  returns 200 for persisted observations within 15 minutes, otherwise 503,
  without collecting on reads. Real deployment and uncached 200 were checked.
- `https://hookstride-monitor-canary.addochris993.workers.dev/health` returns
  200; `/fail` returns 503. These isolated read-only targets let an operator
  test detection/recovery without stopping any application service.
- Better Stack is the selected independent provider for production and staging
  alert acceptance, recipient `support@hookstride.com`. The operator confirmed
  failure and recovery mail from the isolated 503→200 canary drill, plus healthy
  staging API and `/fresh` monitors. The screenshot showed a three-minute
  canary check interval; exact mail times and monitor IDs were not supplied.
  No subscription purchase or account integration is assumed. Follow
  [the setup and alert drill](MONITORING_SETUP.md).

Backend PR #237 is deployed on staging at `8a5a324`; frontend PR #238 is
deployed at `https://hookstride-dev.quarjoba.workers.dev`. PR #239
adds two small copy corrections, deployed and browser-verified at `0b9a1a5`. No production application
deployment or public inbound activation was performed.

The later Support/CLI rollout is deployed on staging at `c1b914c` (PRs #241
and #243); the operator confirmed the deployment finished green. Frontend
PR #242 is deployed at `b1658c0`. Live development public pages and the Support
panel fit 320, 390, 768 and 1440px with no page errors. Health, database/cache
readiness and delivery-pipeline readiness passed after deployment. The new
Support workspace route returns 401 without a control session and also rejects
the delivery-only project key. The operator's live question, "How many event
units remain?", returned a generic model reply instead of verified allowance.
The earlier isolated flow used different wording. Backend PR #245 corrects
that routing and is merged at `3f22710`; frontend fixture PR #246 tests the
exact customer question. After the staging redeploy request, the operator
confirmed a verified Flex balance and accepted-event count. The private
financial values are omitted from this record. Live allowance reading passes;
the live action preview remains untested, while the isolated browser/database
preview flow passes. See the [rollout evidence](../ops/reliability/evidence/staging-support-rollout-2026-11-11.json).

At 22:34 UTC, the independent monitor was observed failing after exhausting
the Cloudflare account's free Durable Object row-read allowance. PR #243's
read-efficiency repair is deployed, but `/fresh` still returns 503 until storage
access recovers. The operator confirmed receipt of the real Better Stack incident
email at `support@hookstride.com`; its timestamp and incident ID were not supplied.
This confirms failure notification, not recovery or alert latency. See the
[quota incident](MONITOR_READ_BUDGET_2026_11_11.md).

One post-deployment synthetic event was accepted and persisted, but the owned
test receiver in the same Cloudflare account returns HTTP 500 / error 1101.
The worker recorded the 500 responses and retained the event for retry. Its
receiver receipt is not verified. Do not count this as a successful end-to-end
delivery or invalidate the earlier finite capacity evidence below. A new
receipt-confirmed check remains necessary after the receiver recovers.

The [strict-encryption acceptance run](../ops/reliability/evidence/staging-encrypted-acceptance-2026-11-11.json)
verified an outgoing 503→200 retry, preserved receiver signing key, a signed
incoming event routed to the receiver, invalid-signature rejection (401), and
deduplication without additional quota charges. This tests the isolated staging
source, not public inbound launch approval.

The [encrypted capacity ramp](../ops/reliability/evidence/staging-encrypted-capacity-2026-11-11.json)
accepted and delivery-confirmed **1,680/1,680** synthetic events: 120 at 1/sec,
600 at 5/sec and 960 at 8/sec, each offered over two minutes. No admission
errors or unknown/pending confirmations remained. The
[15-second queue observations](../ops/reliability/evidence/staging-encrypted-capacity-queue-2026-11-11.json)
started during stage two: sampled ready backlog peaked at four and sampled
oldest ready wait at 0.89s, with no expired leases or blocked credentials.
The final queue was empty. These sampled maxima are not continuous bounds;
external elapsed times include receipt polling and drain. This finite workload
does not establish maximum sustained capacity or an SLA.

Actual deployed frontend checks covered GHS/USD/EUR selection, persisted manual
preference, dated rates, and no horizontal overflow at 320, 390, 768, 1024 and
1440px. Local validation included 613 PostgreSQL tests plus 185 subtests,
runtime/browser suites, real cross-stack flows and both frontend builds.
The backend-dev rootless Docker/network CI passed. See the
[combined evidence](../ops/reliability/evidence/product-readiness-2026-11-11.json)
for exact scope and limitations.

The earlier deployed staging workload evidence is recorded separately in
[the 400-event result](../ops/reliability/evidence/staging-deployed-2026-11-11.json):
400 verified confirmations, no observed HTTP failures, 5.594 confirmations/sec
including generation/polling/drain and 3.879s API p95. This finite workload
is **not** a sustained production capacity claim. It predates this key rollout.

A subsequent [ten-minute signed staging soak](../ops/reliability/evidence/staging-soak-2026-11-11.json)
confirmed all 120 events over 600 seconds at 0.2 offered events/sec, with no
observed admission failures or missing confirmations. This is low-rate
continuity evidence against the previously deployed staging revision, not
high-volume capacity or validation of the new encrypted-key rollout.

## Remaining environment and time gates

| Gate | Next evidence needed |
| --- | --- |
| Production credential recovery | Actual scheduled backups and separately held keyring restored in an isolated environment; business-approved RPO/RTO |
| Independent alerts | Record Better Stack monitor/incident IDs, complete region configuration and timed acknowledgement; actual stopped-scheduler drill. Functional failure/recovery emails passed |
| Monitor/test receiver recovery | Confirm account storage access, resumed scheduled samples, freshness recovery and a signed synthetic receipt after the current quota outage |
| Live Support and CLI publication | Confirm authenticated allowance/preview on staging; production promotion and stable CLI 0.3.2 release remain separate actions |
| WAF/client identity | Actual proxy chain and origin ACL, spoofed-header tests, separate-client throttle tests and enabled WAF rules |
| Production worker isolation | Real production topology/firewall evidence, including external DB reachability; staging network repairs do not certify production |
| Sustained capacity | Longer representative soak, duplicate/fan-out mixes and connection observations before escalating beyond the verified 8/sec synthetic stage |
| Availability | Continued 1/7/30-day observation with adequate whole-window coverage; no invented history |
| Public inbound launch | Independent security review and recorded release approval after the above checks |

The available Cloudflare credential returned no `hookstride.com` zone, so this
session cannot verify or change that zone's WAF rules. It can manage the owned
monitor Workers in the already confirmed account. Production services, database
volumes, payment settings and public inbound activation were not changed.

See [key operations](SIGNING_KEY_OPERATIONS.md) and
[edge validation](EDGE_VALIDATION.md) for exact rollout requirements.
