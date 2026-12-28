# Go data-plane prototype

This is the Go data-plane prototype on `backend-dev`. Django remains the system
used by the existing application. The intake server listens on loopback by default. The
prototype uses a separate PostgreSQL schema supplied explicitly with
`HOOKSTRIDE_DATA_PLANE_DATABASE_URL`. Use disposable data for development.

The prototype accepts the existing single-event and fan-out request shapes
and exposes API-key-scoped event lookup and delivery metrics for reconciliation. It stores only
SHA-256 digests of API keys. Fixture project, key, destination and quota data
are seeded directly by the Go integration tests. Dedicated staging projects can
also use Django-managed keys and destinations through the configuration sync
described below, and the staging dashboard can read Go delivery history.
Signed provider ingress is supported by the private staging pilot. Shopify
and new Custom sources can be provisioned by the dashboard once the staging
Go ingress origin is configured. Native tunnels and production entitlements
remain separate work.

## Public Go staging URLs

Use `https://api-dev.hookstride.com/go` as the Go staging base URL with a
project API key synced to Go.

| Method | Path relative to the Go staging base |
| --- | --- |
| GET | `/health/` |
| POST | `/api/v1/events/` |
| POST | `/api/v1/events/fanout/` |
| GET | `/api/v1/events/` |
| GET | `/api/v1/events/{event_id}/` |
| POST | `/api/v1/events/{event_id}/replay/` |
| GET | `/api/v1/stats/` |
| GET | `/api/v1/delivery-metrics/` |
| POST | `/ingest/v1/{source_id}/` with a provider signature |

Health is anonymous. Event APIs accept project API keys; the dashboard's
read token, history export and destination probes use private Go endpoints.
For a signed staging test, pass the Go staging base URL as `--api-origin`
with `--require-go` to the synthetic or bounded load probe.

A new acceptance commits the event, delivery outbox row and monthly usage
in one PostgreSQL transaction before returning HTTP 201. A matching
idempotency key returns the original IDs without metering again. Single-event
keys are scoped by project and destination. Fan-out keys are scoped by project,
and their fingerprints are independent of destination order. The receipt
table is independent of event payload retention. Fan-out charges one unit per
destination. A quota shortage rejects the entire request.

The Go replay endpoint is `POST /api/v1/events/{id}/replay/`. It queues a new
event with a new delivery ID and stores the original ID in `replayed_from`.
Only delivered and failed events for the authenticated project can be
replayed, and the destination must be active. Replay consumes one quota unit.
Retry the same POST with the same `Idempotency-Key` to retrieve its original
acceptance without creating another replay. The prototype returns the compact
Go event representation for fan-out. Single submission and replay return the
event record with payload, timestamps, and attempt fields. Idempotent retries
return the current retained event record when available. After event pruning,
they return the compact acceptance receipt with its original ID. Event lookup
includes the payload, replay lineage and recorded attempts. It reports the recorded
internal and receiver timings separately. Receiver response bodies are excluded,
and the legacy aggregate duration is null.

`GET /api/v1/events/` lists the authenticated project's delivery history. It
supports limit and offset pagination and filters for status, event type,
destination ID, API or replay origin, receiver HTTP status, and a UTC date
range. The `q` parameter finds an event ID or an event type containing that
text. List results include attempt counts and replay lineage. Use event
lookup for the payload and recorded attempts. Pagination links are relative
to the Go API origin. The list handler limits concurrency and query time
separately from intake.

## Architecture and targets

| Django control plane | Go data plane |
| --- | --- |
| Authentication, accounts and projects | Event ingestion and API key validation |
| Billing and quota policy | Runtime quota enforcement and rate limiting |
| Destination management | Incoming routing, signature verification and fan-out |
| Dashboard API | Durable queuing, delivery, retry scheduling and delivery telemetry |

Django owns configuration and entitlement policy. The Go data plane applies
the effective policy during acceptance and publishes delivery state for the
dashboard to read. Keep dashboard queries isolated from delivery backlog in
the tested capacity envelope. Give long-lived local forwarding and future
tunnel connections their own resource limits.

| Measure | Target |
| --- | --- |
| Regional ingestion p50 | < 10 ms |
| Regional ingestion p95 | < 30 ms |
| Regional ingestion p99 | < 50 ms |
| Initial sustained acceptance | 10,000 events/sec |
| Next sustained milestone | 100,000 events/sec |
| Long-term cluster throughput | 1,000,000+ events/sec |
| Dashboard isolation | Filters remain responsive during a backlog at tested capacity |
| Acknowledged-event durability | Reconcile every acknowledged event after recovery |

Measure regional API response time at the client and server-side intake
independently. The prototype emits `Server-Timing: hookstride_intake;dur=…`
for processing from the Go handler entry through response headers. A healthy
acceptance includes the durable commit. This intake metric excludes
receiver activity because delivery happens after acceptance.

Delivery telemetry needs separate observations for queue age, internal
pre-dispatch work, receiver response, and result persistence. The current
Django worker exposes `internal_pre_dispatch_ms` for lease acquisition,
request preparation and policy checks. It exposes `receiver_response_ms`
from the start of the HTTP request through receiver response headers. This
second value is an observed network interval, inclusive of proxy, connect
and TLS delays where applicable. Attempts without response headers and
older rows have a null receiver timing. `duration_ms` retains its existing
meaning for legacy clients. The delivery metrics API aggregates each field
over its own available samples and reports the receiver sample count.

The Go worker stores `event_age_ms` at claim (including earlier retry delays),
`internal_pre_dispatch_us` from the start of the claim through request signing,
`due_wait_ms` from when work became eligible (or when its previous lease
expired), and nullable `receiver_response_us` from the start of the HTTP request through
response headers. The latter includes proxy, TLS and network time. Attempts
without response headers have no receiver sample. Result writes happen after
both intervals. Go attempts are available in the prototype database.

## Read-only delivery metrics

`GET /api/v1/delivery-metrics/?days=1` returns metrics for the project associated
with the bearer API key. It supports windows of 1, 7 and 30 days, with 7 as the
default. Event outcomes and persisted attempts share one rolling UTC cohort.
The queue snapshot includes older work and distinguishes ready, scheduled,
actively leased and interrupted deliveries. Each receiver-response and
queue-wait metric carries its own sample count. The legacy duration field is
null because the prototype records the individual phases.

Identical requests for the same project and time window share a snapshot for
up to three seconds. The process bounds the cache at 128 snapshots. Every
request still checks the current key and project in PostgreSQL. The response's
`window.end` gives the timestamp of the returned snapshot.

The endpoint has its own two-connection pool, two concurrent request slots and
a two-second deadline. These limits reserve application capacity for other
routes when a metrics query is busy. The prototype still shares a PostgreSQL
server, so production dashboard isolation remains a benchmark requirement.

## Sync a Django staging project into Go

Create a dedicated project in staging Django with a finite monthly quota,
without a subscription or any prior Django intake. Add a destination and issue
an API key in Django. Run the Go binary's `init-schema` command against the
isolated Go database. In the staging Django operator environment, set
`HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL` through the secret environment to
the same Go database, then run:

```sh
python manage.py sync_go_project --project "$HOOKSTRIDE_STAGING_PROJECT_ID"
```

Send this project's test traffic exclusively to the Go origin. Go tracks
its own usage in the isolated database. The sync copies the project ID
and quota, active destination IDs, and active key digests with their expiry
times. Events, receipts and usage are excluded from the copy. Use the separate
synthetic worker with an explicitly configured test receiver, or opt in to
Django-managed delivery through the project worker below.

Set `HOOKSTRIDE_GO_DELIVERY_PROJECT_ID` on the **Django staging API** to the
same pilot UUID before submitting events. Django rejects new delivery writes
for that project with `GO_DELIVERY_REQUIRED`, leaving its Go configuration
eligible for sync. This guard also applies to the project configured for Go
dashboard reads. Existing Django deliveries can finish and existing outbound
idempotency receipts remain available during migration.

Refresh once per minute during a sustained staging run and immediately after
changing keys, destination availability or project configuration. Updates
apply atomically for each project. A refresh disables the Go copy if the
Django project is missing, deactivated or ineligible. If refreshes stop or
fail, the copy expires after five minutes and Go refuses its keys for intake,
event lookup and metrics. Treat a nonzero exit from the refresh as a staging
configuration failure. This bridge provides bounded configuration propagation
for staging. Production needs its own revocation and entitlement rollout.

## Deliver to Django-managed staging destinations

In the Django operator and Go worker secret environments, set the same
`HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY` to a dedicated base64-encoded 32-byte key.
Run `init-schema` against the Go database before refreshing or starting the
worker. Start with a dedicated staging project and issue a delivery-enabled refresh:

```sh
python manage.py sync_go_project --project "$HOOKSTRIDE_STAGING_PROJECT_ID" --enable-delivery
```

This option requires every active destination to use HTTPS on port 443 and
have an encrypted signing key in Django. The sync encrypts each receiver URL
and signing key together for the worker, bound to the project and destination
IDs. Include `--enable-delivery` on subsequent refreshes to keep the encrypted
configurations current. An intake-only refresh clears the encrypted receiver
configurations and pauses their queued deliveries. Those destinations remain
assigned to the project worker, which can resume after a delivery-enabled refresh.

Set `HOOKSTRIDE_GO_DELIVERY_PROJECT_ID` to the Django project ID and
`HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY` to the filtering proxy URL. Run
`hookstride-data-plane deliver-project` with the Go database connection in
the worker's environment. Isolate its network access to PostgreSQL and the
explicit proxy. The proxy must filter DNS resolution and connections to block
private and metadata addresses. The worker verifies receiver TLS and does not
follow redirects.

The worker serves up to four in-flight requests for one project and selects
the destination of each queued event. Expired or disabled configurations pause
new claims until refreshed. A decryption failure defers the job without
consuming its receiver retry budget. In-flight requests can finish using the
configuration they claimed. Use one worker mode per staging project.

## Synthetic outbound worker

Run `init-schema` before `serve` or `deliver-synthetic`. The schema update
backfills existing outbox rows. Stop older prototype processes before applying
the update. The worker runs separately from intake, with its own database pool
and four concurrent requests. Each worker process serves one dedicated synthetic
project and destination.

Configure `HOOKSTRIDE_SYNTHETIC_PROJECT_ID`, `HOOKSTRIDE_SYNTHETIC_DESTINATION_ID`,
`HOOKSTRIDE_SYNTHETIC_RECEIVER_URL`, and `HOOKSTRIDE_SYNTHETIC_EGRESS_PROXY` for the
operator-managed fixture. The receiver must use HTTPS on port 443. The egress
proxy must enforce public-address resolution and connection restrictions. Pass
`HOOKSTRIDE_SYNTHETIC_SIGNING_SECRET` through the local secret environment and
configure the same secret on the receiver. The worker uses the configured proxy
for every request, verifies TLS and treats redirects as terminal. This command
is for synthetic events and fixtures.

Each job has a 30-second lease and an 8-second HTTP budget. The claim statement
releases its database connection before the HTTP request starts. The worker
commits attempt history, event status and retry scheduling together. An expired lease can be reclaimed.
If a receiver accepts just before the worker dies, the receiver can see the same
event ID again and should deduplicate it. An interrupted attempt may be absent
from the persisted history. Successful 2xx responses end delivery. Transport
errors, 408, 409, 425, 429 and 5xx can receive up to five delayed retries with
jitter and a bounded `Retry-After`. A known failure to reach the configured
proxy or an unconfirmed CONNECT outcome defers the job without charging a
receiver attempt. A policy denial is terminal. Unattributed transport failures
retain the normal receiver retry limits and have no receiver timing sample.
Failed attempts save a coarse failure type. Structured worker logs cover
expired leases, overdue queue waits, recoverable infrastructure, and failed
result commits without including secrets, payloads or receiver URLs.

These rules carry over the production Django incident findings. PostgreSQL
owns the due clock and the retry budget. Workers poll due rows directly, use
expiring fenced claims, and only count an attempt when its outcome commits.
A recorded HTTP acknowledgement ends delivery even if reading its response
body fails. Keep these properties when wiring the Go delivery history into the
dashboard and adding multi-tenant dispatch.

## Source files

- `single_event.go` handles single-event requests.
- `fanout.go` owns fan-out request formats and response handling.
- `event_lookup.go` owns event lookup and its project-scoped SQL.
- `delivery_metrics.go` and `delivery_metrics.sql` own the metrics response and snapshot query.
- `idempotency.go`, `quota.go` and `outbox.go` own their respective database operations.
- `store.go` coordinates those operations in one acceptance transaction.
- `intake.go`, `validation.go` and `http.go` hold shared submission, validation and transport code.
- `delivery_claim.go` and `delivery_result.go` own leases and atomic result writes.
- `delivery_request.go` builds the signed event envelope.
- `delivery_transport.go` enforces the configured proxy and classifies connection failures.
- `delivery_retry.go` owns the retry policy.
- `delivery_worker.go` runs bounded dispatch and records separate timing intervals.
- `delivery_config.go` wires the synthetic receiver and its egress transport.

## Identify the running data plane

Before a load test, query `/health/` on the same origin that receives events.
The Go service returns `"runtime": "go"` and sends the
`X-Hookstride-Data-Plane: go` response header on its routes. A binary built
from a clean Git checkout also reports its revision in the health response
when Go embeds the VCS metadata. Inspect the `Server-Timing` intake
metric on event submissions and record the database provider and region
separately from client-request latency. The Django Coolify staging stack is
defined independently of this prototype.

From the repository root, `docker compose -f docker-compose.go-dev.yml up --build -d`
starts Go intake, event lookup, and delivery metrics against a dedicated local
PostgreSQL fixture. The API is published on `127.0.0.1:8088` by default. The
synthetic worker remains a separate command with an explicit filtering proxy.

## Run the isolated Go staging stack

From the repository root, use `docker-compose.go-staging.yml` for a dedicated
staging project with Django-managed destinations. The stack runs Go intake,
the project worker, a private PostgreSQL database with a persistent volume,
and a Django process that refreshes the project configuration every minute.
The config-sync image installs locked Python wheels and runs the management
command directly. Dashboard asset collection stays in the Django web build.
The filtering proxy shares an internal network with the worker and has a
separate Internet connection. The worker's only other network leads to its
private database. The worker uses a proxy alias scoped to the egress bridge.

Coolify can attach the worker to its externally routed resource bridge.
The staging deployment sets a custom start command that runs the isolation
hook after Docker Compose starts. The hook removes external worker networks
and verifies that both private bridges are present. The Go worker refuses to
start with a direct default route.

If configuring the staging app manually, set its Custom start command to
the following, substituting the Go app's Compose project label for PROJECT.

```sh
docker compose --project-name PROJECT up -d && sh deploy/egress/enforce_worker_isolation.sh PROJECT --repair go
```

Set these values in the staging operator's secret environment:

| Variable | Value |
| --- | --- |
| `HOOKSTRIDE_GO_STAGING_POSTGRES_PASSWORD` | Password for the stack's private Go database |
| `HOOKSTRIDE_GO_STAGING_DJANGO_SECRET_KEY` | A dedicated Django secret of at least 50 characters for the sync process |
| `HOOKSTRIDE_GO_STAGING_SOURCE_DATABASE_URL` | TLS PostgreSQL URL for the staging Django database, using a read-only role with access to project, account, key, destination, subscription and usage data |
| `HOOKSTRIDE_GO_STAGING_SOURCE_SIGNING_KEYS` | Django staging signing keyring JSON |
| `HOOKSTRIDE_GO_STAGING_SOURCE_SIGNING_KEY_ID` | Active source key ID when it differs from `k1` |
| `HOOKSTRIDE_GO_DELIVERY_PROJECT_ID` | Dedicated staging project UUID |
| `HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY` | Separate base64-encoded 32-byte key for encrypting Go delivery settings |

Use the dedicated project and HTTPS destination requirements above. If you run
the Go stack without Django staging on the same host, create the private history
network before starting it:

```sh
docker network inspect hookstride-staging-go-history >/dev/null 2>&1 ||
  docker network create --internal hookstride-staging-go-history
docker compose -f docker-compose.go-staging.yml up -d --build --wait
curl -fsS http://127.0.0.1:8089/health/
```

In Coolify, keep exactly one application in the Hookstride staging environment
on `backend-dev` using `docker-compose.go-staging.yml`. GitHub Actions deploys
the verified revision to Django staging first and then to Go staging. The
GitHub staging environment's `COOLIFY_STAGING_TOKEN` must be able to read
the Coolify staging environment and read, update and deploy both applications.
Coolify 4.7.9 hides the custom Compose start command unless the API token
has `read:sensitive` access to the Go app. To preserve the Django token's
existing permissions, set `COOLIFY_GO_STAGING_READ_TOKEN` in the GitHub staging
environment to a token with `read` and `read:sensitive` access to the Go app.
CI uses it only for the Go application configuration reads. The Go deployment
checks command visibility before it changes the app.
Coolify's native auto deploy is disabled when CI pins the verified commit.

The API publishes on the host's loopback address. Set
`HOOKSTRIDE_GO_STAGING_PORT` to change the host port. Use the Go address
for this project's submissions and delivery lookups. The Django Coolify
staging application serves its own origin during migration.

The Go destination probe service uses the private dashboard bridge for
authenticated checks and the same filtered egress proxy as the delivery worker.
It has no published port or database credentials. The check sends an HTTPS
HEAD request, does not follow redirects, and treats a response from a
POST-only receiver as reachable. A signed POST still verifies actual delivery.

`init-schema` runs once and exits successfully before the API and config sync
start. Keep its `restart: "no"` policy explicit so Coolify leaves the completed
container stopped.

The worker waits for the first successful Django refresh. Sync health requires
a successful refresh within the last two minutes. A failed refresh clears
the health marker. The five-minute configuration expiry pauses authorization
and new delivery claims if refreshes stop. A successful refresh allows the
worker to resume the same queued deliveries.

On the staging host, run the synthetic check against the loopback API and
an owned HMAC-verifying receiver. Set `HOOKSTRIDE_TEST_API_KEY` and
`HOOKSTRIDE_TEST_RECEIPT_TOKEN` through the staging secret environment:

```sh
python ops/reliability/synthetic.py --execute --confirm-test-project --require-go \
  --api-origin http://127.0.0.1:8089 \
  --destination "$HOOKSTRIDE_TEST_DESTINATION_ID" \
  --receiver-origin "$HOOKSTRIDE_TEST_RECEIVER_ORIGIN"
```

The probe checks the Go runtime before sending and verifies that a signed
receipt matches the same delivered event in Go. A successful report has the
`go_reconciled` stage. A timeout leaves the result unknown so a temporary
delay is visible without being counted as loss.

For hosted load checks, run `ops/reliability/load_test.py --require-go` against
the isolated Go staging origin or its loopback listener on the VPS. Use a
test-only destination backed by the signature-verifying receipt receiver.
Run the outbound case first, then add `--inbound-source SOURCE_UUID` for the
incoming case. The dedicated Custom source must match
`hookstride.synthetic.delivery` and route it to that one destination. Supply
the API key and receiver read token through `HOOKSTRIDE_TEST_API_KEY` and
`HOOKSTRIDE_TEST_RECEIPT_TOKEN`, and the Custom signing secret through
`HOOKSTRIDE_TEST_INBOUND_SECRET` for the incoming case. Start with one event
per direction before increasing the rate and total within the available
staging quota. `--execute --confirm-test-only` opts into sending traffic.
The report records HTTP acceptance and independently verified delivery
percentiles. Delivery confirmation includes receiver polling.

### Connect the staging dashboard

To display Go history for the dedicated staging project, set
`HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN` in the Go configuration refresh and
the Django staging API secret environments. Generate a dedicated token by
prefixing the output of `openssl rand -hex 32` with `whdr_`. The refresh
stores only a project-bound hash. This credential authorizes event listing,
event lookup, activity exports, delivery totals and metrics. Intake and replay require a
project API key.

On the same Docker host, Django staging creates the internal
`hookstride-staging-go-history` bridge and the Go API joins with the
`hookstride-go-dashboard` alias. Deploy Django first, as the staging workflow
does. If you set `HOOKSTRIDE_GO_DASHBOARD_NETWORK` to a custom network
name, use the same name in both apps. The APIs share this bridge and the
Go worker keeps its isolated egress. The Go host port remains on loopback.
In the Django staging API, set
`HOOKSTRIDE_GO_DASHBOARD_PROJECT_ID` to the same project UUID and
`HOOKSTRIDE_GO_DASHBOARD_ORIGIN` to `http://hookstride-go-dashboard:8088`.
For separate hosts, use a private HTTPS origin reachable from the Django
container.

Confirm the bridge from inside the Django staging API container:

```sh
docker exec "$DJANGO_STAGING_API_CONTAINER" python manage.py shell -c \
  'from django.conf import settings; from apps.events.go_history import delivery_stats; from apps.webhooks.models import Project; delivery_stats(Project.objects.get(id=settings.GO_DASHBOARD_PROJECT_ID)); print("Go dashboard connection verified")'
```

Run the signed-delivery probe above and look up its reported event ID in the
dev project's delivery logs. The public receiver, Go event lookup and dashboard
should show the same delivered event.

Django still checks workspace membership and redacts payload fields in the
delivery inspector. The selected project's event list, detail, totals and
metrics come from Go. Dashboard developers can export filtered CSV summaries
and redacted JSON event details. Exports use a read-only snapshot with a byte
budget and report when results were truncated. Dashboard replay remains closed
while Go API replay is available to authorized project API keys. A missing Go
connection or expired configuration produces a delivery history error.

## Django data-plane retirement

The target keeps Django responsible for accounts, projects, destinations,
credentials, billing policy, and the dashboard. Go owns intake, outbound
delivery, retry scheduling, and delivery telemetry. Remove the legacy Django
event routes and delivery tasks from the staged deployment after the equivalent
Go entry points work with Django-managed configuration and callers have
switched. Preserve accepted work and its stable IDs through cutover. Release
access to the legacy delivery tables and the recovery process after the old
outbox is drained and rollback verification is complete.

## Verify in a disposable database

From this directory with Go 1.27.4 or newer:

```sh
docker run -d --rm --name hookstride-data-plane-test \
  -e POSTGRES_DB=hookstride_data_plane_test \
  -e POSTGRES_PASSWORD=fixture-only \
  -p 127.0.0.1:55432:5432 postgres:17-alpine
docker exec hookstride-data-plane-test pg_isready -U postgres
export HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL=postgresql://postgres:fixture-only@127.0.0.1:55432/hookstride_data_plane_test?sslmode=disable
go test -race -count=1 -v ./...
```

With the same disposable database running, exercise Django-managed configuration
through the real Go HTTP API from the repository root:

```sh
(cd dataplane && go build -o /tmp/hookstride-go-sync-test .)
HOOKSTRIDE_DATA_PLANE_TEST_BINARY=/tmp/hookstride-go-sync-test \
  uv run pytest -q tests/test_go_project_sync.py
```

The cross-runtime test uses `HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL` from the
Go test setup above and a separate Django test database. It verifies tenant
isolation, rotation, destination changes, quota, idempotent receipts and
configuration expiry across the Go write and read paths.
When finished, run `docker stop hookstride-data-plane-test`.

The test submits concurrently with two tenant keys, checks recovery after a
forced Go process exit, and verifies an abandoned response via a retry with
the original idempotency key. It reconciles accepted IDs against owner-scoped
lookups and PostgreSQL outbox and usage counts. It also checks cross-tenant
denial, idempotency conflicts, rollback on an outbox write failure and
all-or-nothing fan-out at the quota boundary.
This test covers a Go process failure while PostgreSQL remains available.

The worker tests use separate tenant receivers with real TLS and independently
verify each signature. They exercise delivery for one tenant while the other
receiver stalls, retry scheduling, and recovery after an acknowledged receiver
response whose result was never persisted. The tests also check replay with the
same event ID, stale lease rejection, and a missing receiver timing on timeout.

The earlier multi-tenant run acknowledged 57 requests. Its record probe
failed before requesting any event because a Control token was missing, and
the receiver attempts did not check Hookstride delivery signatures. Those
logs leave the accepted events unverified. Future delivery chaos runs need
authenticated event lookups and independent signature verification at the
receiver, with missing evidence reported separately from proven data loss.

The PostgreSQL implementation is a baseline for the regional ingestion
targets. Benchmark acceptance, a hot project, many projects, queue recovery,
and dashboard queries independently before selecting the production queue.

### Reproducing the ingestion latency gate

Use an empty, disposable PostgreSQL database on loopback named
`hookstride_data_plane_test`. Run from the `dataplane` directory with its DSN
in `HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL`:

```sh
HOOKSTRIDE_INTAKE_LOAD=1 go test -count=1 -run '^TestIntakeLatencyUnderTenantLoad$' -v .
```

Each run submits 100,000 unique idempotent single-event requests over HTTP,
with 48 concurrent clients, two projects and concurrent delivery-history reads.
The default 12 writer connections match the serving process. The test fails on
an unsuccessful request, a history read error, any difference between expected
events, usage, receipts and outbox rows per project, or a p99 of 50 ms or higher
for either server ingestion or the full HTTP round trip. The workload leaves
the outbox pending so external receiver latency is excluded. For independent
repeats, start with a fresh database each time. This closed-loop benchmark
measures local performance at the achieved rate. Regional latency and sustained
throughput under a specified arrival rate require a deployed load test.

The managed ingress benchmark uses the same disposable database setup and
checks 100,000 signed requests through the canonical Go `/ingest/v2/` handler.
Eight clients submit equal numbers of Custom and Shopify events with one
matching destination. The test reconciles signed receipts, events, allowance
debits and queued deliveries, and requires an HTTP p99 below 50 ms.

```sh
HOOKSTRIDE_INTAKE_LOAD=1 go test -count=1 -run '^TestManagedInboundStagingBenchmark$' -v .
```

To run both checks on a GitHub-hosted CI runner, select **Backend dev API + Docker
Compose checks** on `backend-dev` and enable **isolated_go_load** when starting
the workflow. The run creates a disposable loopback database and uses synthetic
credentials. It does not touch the staging workspace allowance, contact an
external destination, or measure latency through the public proxy.

### Open-loop v2 acceptance and mixed delivery measurements

With the same disposable PostgreSQL database guard, run:

```sh
HOOKSTRIDE_OPEN_LOOP=1 go test -count=1 -v -run '^TestOpenLoop(ProjectIsolation|BoundedAuthWaitCandidate|SevenProjectCapacity)$' .
HOOKSTRIDE_OPEN_LOOP=1 HOOKSTRIDE_SUSTAINED_LOAD=1 go test -count=1 -v -run '^TestOpenLoopSustainedCapacity$' .
HOOKSTRIDE_MIXED_LOAD=1 go test -count=1 -v -run '^TestV2MixedAcceptanceDelivery$' .
```

The open-loop fixture offers requests independently of prior responses, counts
missed generator offers and rejected HTTP responses, and reconciles each
acknowledged identity to a durable receipt, usage entry, and outbox row. It
reports per-project p50/p95/p99 for the actual scheduled-to-response interval,
request execution, generator queue, server ingestion (excluding admission),
and separate rejection latencies. Store stages include credential resolution,
rate reservation, persistence (including grouping/commit), with sample counts.
The 520 requests/s seven-project tests use a deliberately larger candidate
in-memory admission profile, not a default, a production capacity promise, or
a deployed configuration. The sustained fixture lasts 30 seconds.

The mixed fixture offers 600 canonical v2 events (200 each to three independent
projects, 150 requests/s in fixed bursts), runs concurrent delivery workers
and verifies every real TLS/HMAC receiver request. One receiver delays replies
by 40ms; another fails once with 503 and must recover using the unmodified
first-retry delay. It reports admission, due-to-claim, age at first claim,
internal pre-dispatch, actual receiver response, final attempt age, and retry
lateness separately, with counts and maxima (a single retry is one observation,
not a percentile). It samples leased plus pending outbox depth every 200ms
through the offer and drain windows, not a precise inter-sample maximum.
All acknowledgements, receiver identities, attempts, quotas, outbox and permit
counts must reconcile. No attempt is made against a live service.

Use a fresh database for independent repetitions. Record CPU budget, memory,
database version/configuration, concurrent load, WAL/checkpoint timing and
resource pressure. Do not relax `fsync` or `synchronous_commit` just to improve
reported latency. Separate accepted requests from rejections and do not hide
the generator delay or the scheduled retry tail. These are local fixture
measurements; network, proxy, and multi-host commissioned fleet performance
remain separate acceptance tests.

The single-event writer groups up to 16 waiting requests for the same API
credential in one PostgreSQL transaction. It sends no successful response until
the commit completes with synchronous WAL flush. A definitive quota rollback
falls back to separate transactions to allocate the remaining allowance.
Ambiguous database failures are returned to clients, which can retry with
their original idempotency keys.

### Private inbound staging pilot

The Go API accepts signed JSON at `POST /ingest/v1/{source_id}/` when the
operator mounts a read-only secret file into the Go API container and sets
`HOOKSTRIDE_GO_INBOUND_CONFIG_FILE` to its container path. The file-backed
pilot uses the existing loopback staging listener.
Reload source configuration by redeploying the API.

The file contains a JSON array. Each source has a unique UUID `id`, the
staging `project` UUID, a `provider` (custom, github, stripe, paystack or shopify),
a unique provider signing `secret`, and a `routes` array. A route requires
`event_pattern` and a project-owned `destination` UUID. An optional
`reference` restricts it to a preconfigured value in the signed body.
An asterisk at the end of an event pattern matches a prefix. GitHub uses
the event type `github.event` because the event-name header is unsigned. Shopify uses the app signing secret and the
event type `shopify.event`. It deduplicates raw-body retries because the
Shopify topic and delivery ID headers are outside the signature.
Keep the source file in deployment secret storage.

Each authenticated upstream message commits one usage debit and a compact
source-scoped receipt, including messages with zero matching routes.
All matched destinations acquire durable outbox entries in that transaction.
Concurrent retries return the original receipt. Reusing a signed event ID
with different bytes returns HTTP 409. Compact receipts persist independently
of terminal delivery log retention. The outbound worker signs each queued
delivery and uses its stable ID across retries. Receivers must deduplicate
that ID if a worker loses confirmation after the receiver processes a request.
#### Dashboard-managed Shopify and Custom sources

Shopify and new Custom sources can receive a Go HTTPS ingest URL when the staging edge
publishes only the signed ingress path. Coolify staging uses
`https://api-dev.hookstride.com/go/ingest/v1/{source_id}/` through Traefik.
The router matches only POST and a full source UUID, with body, rate and
concurrency limits. Existing Django ingress URLs keep their own path.
Project API-key calls use the separate public Go router. The service-token
endpoints and file-based pilot stay private.

Configure the Go staging resource with a dedicated 32-byte base64
`HOOKSTRIDE_GO_INBOUND_CONFIG_KEY` and set
`HOOKSTRIDE_GO_STAGING_SOURCE_INGRESS_KEY` to the staging Django ingress
encryption key. The Go API and config-sync share the dedicated inbound key.
Clear `HOOKSTRIDE_GO_INBOUND_CONFIG_FILE` before enabling managed sources.
The Django staging default for `HOOKSTRIDE_GO_INBOUND_ORIGIN` is
`https://api-dev.hookstride.com/go`. For this prefixed URL, Django checks the
public edge before advertising Shopify or Go-managed Custom source creation.
If using a dedicated ingress hostname instead, configure its HTTPS origin
after verifying the edge publishes only the signed ingress route. Only the configured Go pilot
project can set up these managed connections. Existing Custom sources keep
their current URL and delivery runtime. New Go-managed Custom sources route by
event type and can use the copyable signed test URL in Connections. Do not reuse Shopify app signing
secrets across sources in that project.

The control API stores encrypted connection credentials and destination
routing. Config-sync projects encrypted snapshots to the Go database on its
normal refresh interval. Go verifies the provider signature on the original
body, deduplicates retries, and charges and routes the event.
Allow one sync interval after creating a source or changing its settings.
