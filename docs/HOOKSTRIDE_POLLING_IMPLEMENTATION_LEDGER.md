# Checkpoint 2B — durable polling implementation ledger

Owner approved the HTTP push + durable polling plan on 2026-12-16. The architecture is recorded in the dashboard integration plan at 73bc066 (PR #898). This branch starts from accepted backend-dev 5c3f7d9 to avoid duplicating scoped-key changes. Reconcile the accepted Checkpoint 2A and billing changes before activation; do not merge either workstream twice.

Approved packaging: HTTP and basic polling on Free/Flex/Team and future Enterprise, 1/3/10 consumer groups per polling destination for Free/Flex/Team, custom bounded Enterprise groups, existing destination ceilings and retention, no additional credits for polling/acknowledgement/redelivery. Enterprise quote enforcement and measured concurrency/batch/wait bounds remain dependencies; do not fabricate unlimited custom capacity. Keep existing advanced feature tier mapping.

First slice: additive Django Endpoint.transport and Go destinations.transport fields with persistent HTTP defaults. Database constraints explicitly forbid polling until every routing, admission and worker path is safe. Canonical approved group limits are recorded in plan_policy without advertising unimplemented capabilities. Tests check legacy inserts and reject unsupported transport in both stores, including mandatory disposable PostgreSQL CI. No public polling API, consumer storage, offsets or entitlements enabled yet. No pricing changes or deployment.

Next slices: immutable transport-aware configuration and destination management, durable ordered stream and consumer state, atomic mixed fan-out with no HTTP outbox for polling deliveries, credentials and poll/ack authorization, retention/drain and plan enforcement, dashboard/SDK/docs, load and staging acceptance. Use narrowly reviewed PRs and fresh backend-dev base; keep old HTTP behavior and accepted data intact.

## Slice 2 — ordered stream and consumer storage

Dependent draft starts at #900 revision 504902d; retarget to accepted backend-dev after #900 merges. Both #898 and #900 had passing CI and zero open findings when marked ready. Keep those review candidates intact. New inactive PostgreSQL stream/item/consumer records, transport-bound foreign key, event ownership guard, retention protection and row-locked idempotent publication primitive. No additional payload, quota debit or HTTP outbox job. No caller or public polling API yet. Disposable rollback-only test covers HTTP stream rejection, tenant denial, duplicate publication, rollback-safe positions, acknowledgement bounds and retention protection. Concurrent publication/ack, version fencing, transport-aware routing, API authorization, entitlement admission, role grants and retention cleanup remain required. Assess destination index startup impact. Future reads must join the full event ownership tuple.

- Added internal bounded batch read and monotonic acknowledgement SQL primitives (PUBLIC execute revoked), with full ownership join, stream-before-consumer lock order and explicit retention-gap / unseen-ack errors. Reads redeliver unacknowledged items and track the highest returned position; acknowledgements cannot rewind or exceed that window. Fixture covers separate consumers, retries, invalid batch size, tenant denial, unseen acknowledgement, exhaustion and retention gaps. The 100-item bound is an internal safety ceiling, not a published plan limit. No external caller yet: credential checks, transaction/response semantics, grants and concurrent publication/ack/retention acceptance remain mandatory. #900 and #902 previous exact revision database tests and API/Compose checks passed; #903 removal backend checks passed after lint correction. Fresh CI required for this slice.

- Credential boundary: dedicated digest-only, expiring consumer credentials with independent read/ack grants, composite ownership FK and revocation. Atomic authorized read/ack SQL wrappers hold the current key/project/destination lock through the operation and deny foreign consumers, projects, expired or revoked grants. PUBLIC execution revoked. Disposable tests cover permissions, expiry, revocation and exact consumer binding. No public HTTP route, token issuance or plan management yet; the deployment fence remains. A future caller must use a dedicated polling token parser, server-authoritative group entitlement and least-privilege DB role. Concurrent revocation/ack and transport activation remain acceptance prerequisites. Previous batch/ack fixture passed in run 49846404401. Full CI pending.

## Slice 3 — polling HTTP contract and Go store adapter

Based on accepted backend-dev 69b6026 (#902 merged). All five recorded post-merge workflows passed (CI, Go reliability, disposable fleet, paid publisher, CodeQL). Added isolated versioned poll and ack route handlers, independent whpc_ token parser, strict bounded JSON, safe error translation, string offsets to avoid JavaScript precision loss, and explicit database commit before response. The Go adapter only calls the authenticated SQL wrappers, with a full event ownership join. The initial batch cap (10) and shared request concurrency (4) are safety defaults for tests, not final commercial limits. No public runtime route registration, credential issuance, or transport activation yet; production must enforce consumer admission, retention, byte/time budgets, rate limits, routing and gateway safety. Tests exercise HTTP validation, credential namespace separation, precise offsets and safe error responses. PostgreSQL adapter and concurrent acceptance tests remain necessary. No pricing changes.


## Leased runtime acceptance (follow-up, before activation)

The earlier cursor primitives are retained as dormant owner-only compatibility
fixtures. They did not provide exclusive load balancing. The commissioned
runtime now uses bounded per-delivery lease rows: within one consumer group
concurrent workers claim disjoint eligible positions, independent groups see
their own events, expired or invalidated-epoch leases redeliver unacknowledged
work, and exact credential/lease/position acknowledgements cannot cross tenant,
group, or an earlier unacknowledged hole. Polling progress exposes actual
per-delivery group claims/acks without representing HTTP delivery. Lease
receipt and runtime signature gates prevent old cursor binaries or role grants
from advertising a live capability. The reviewed staging operator must
separately authorize and verify role/TLS setup and target-specific fence
activation; neither production nor live configuration changes are made here.
