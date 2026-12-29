# Continuously hosted external monitor and isolated test receiver

This is a small, separate Cloudflare deployment, outside the Contabo backend
host. It uses a SQLite Durable Object, so it does not require D1 permission.
It makes no payment requests and stores no customer event payloads.

## Monitor

The production monitor is configured for the Hookstride Cloudflare account and custom domain:

`https://monitor.hookstride.com/report.json`

The former deployment in a different account was deleted; deploy only to the pinned production account. A new Durable Object starts with no historical samples; do not backfill unobserved outages.

Reports at `/reports/1.json`, `/reports/7.json` and `/reports/30.json` use the
same schema as the existing Python monitor. A scheduled trigger and a durable
alarm collect four fixed HTTPS checks every five minutes. Samples are unique
per service/time slot; duplicate invocations cannot overwrite evidence. Two
consecutive failures open an incident, two successes resolve it, and missing
samples do neither. Retention is 90 days for samples and 365 days for resolved
incidents. Unresolved incidents are retained. There is no public write endpoint.

All expected time slots count toward coverage. Missing/unknown samples are
excluded from observed availability and included in the missing count.
Availability remains null below 95% coverage of the whole selected window;
new deployments cannot publish a 30-day uptime number immediately.
The report exposes scheduler lag and becomes `unknown` after two missed slots.

Deployment and validation:

```sh
npm ci
npm test
npm run check
# Confirm the authenticated account matches the account_id in wrangler.jsonc.
npx wrangler whoami
npm run deploy
```

The report contains only service names, states, timestamps, region context,
coverage and incident transitions. The geographic value is explicitly a
Cloudflare Durable Object **placement hint**, not measured geographic provenance.
SQLite writes are append-only at the application level, not cryptographically
tamperproof. Operator account access and storage recovery must be controlled.

Cloudflare is independent of the backend host, but shared with the website's
hosting provider. Better Stack is the selected independent alerting provider;
[staging acceptance and production setup](../../../docs/MONITORING_SETUP.md)
records the required configuration and real notification drill. Do not interpret
missing samples as uptime. Account setup and alert receipt remain operator
acceptance items until evidence is recorded.

`GET /fresh` returns 200 only while persisted observations are no older than
15 minutes; otherwise 503. It is uncached and never collects on read. An
external HTTP monitor can therefore detect a dead scheduler even while this
Worker itself still responds. The isolated `wrangler.canary.jsonc` deployment
exposes `/health` (200) and `/fail` (503) for changing a disposable Better Stack
monitor's target during an alert/recovery drill, without interrupting deliveries.

Freshness uses a single indexed observation lookup, rather than calculating
historical coverage. History uses daily aggregates and only scans raw samples
at the two partial-day boundaries; reports are reused within the current
five-minute slot and invalidated when a new observation is committed. Existing
samples are backfilled transactionally once. Missing slots stay missing.
Storage failures return an uncached 503, never a healthy response or invented
availability. The shared account's free-tier quotas still apply; a local
90-day runtime read-budget test is not a guarantee about all account usage.
See [the quota incident and validation](../../../docs/MONITOR_READ_BUDGET_2026_11_11.md).

To show the history on the existing status page, configure the frontend
`HOOKSTRIDE_MONITOR_PUBLIC_REPORT_URL` to the `/report.json` URL. Keep that
binding in the frontend deployment's source configuration so later deployments
preserve it. Do not deploy the whole frontend merely to create a monitor.

## Dedicated staging receiver

The separate `wrangler.receiver.jsonc` deploys
`hookstride-staging-receiver`, with its own Durable Object and **no project API
key**. It refuses all traffic with 503 until both runtime secrets exist:

- `SIGNING_SECRET`: one-time secret returned when creating the test destination.
- `RECEIPT_TOKEN`: a separate random 32+ character token for private receipt reads.

Store the secrets in a restricted temporary JSON file outside the repository,
then use `wrangler secret bulk <file> --config wrangler.receiver.jsonc`. Never
put the staging project API key in this receiver or the monitor.

`POST /hookstride` verifies the timestamped raw-body HMAC and checks the signed
event ID/type against the headers before persisting anything. It accepts only
`hookstride.synthetic.delivery` events containing a random `probe_id` and
`synthetic: true`. It stores only probe/event identifiers, attempt count and
receipt time for seven days. A receipt is unique by probe ID and event ID.
Conflicting IDs return 409. `GET /receipts/<probe-id>` requires the separate
Bearer receipt token and returns verified receipt metadata, never payloads.
`GET /summary` requires the same token and returns only verified receipt and
attempt counts plus the most recent receipt time, for reconciliation.

Synthetic payloads can choose one of four bounded `scenario` values:

| Scenario | Receiver behavior |
| --- | --- |
| `success` | Durable receipt before 200 |
| `retry_once` | Initial 503 + Retry-After 2, then durable receipt + 200 |
| `rate_limit_once` | Initial 429 + Retry-After 2, then receipt + 200 |
| `permanent_failure` | 400 without creating a successful receipt |

The receiver is a synthetic test target, not a customer integration. Its own
single-object throughput and network latency are part of any measurement and
must be included when interpreting capacity results.

## Controlled capacity ramp

The original `load_test.py` pilot retains its 100-event/2-per-second limits.
`capacity_test.py` is a separate, explicit staging-only ramp. It verifies the
exact project UUID before running, checks known allowance, limits the entire
run to 5000 events, uses up to 100 client threads and never offers more than
50 events/second. It stops at the first failed or pending stage. It cannot buy
credits, change quotas, relax server throttles or target production.

```sh
python ../capacity_test.py \
  --api-origin https://api-dev.hookstride.com \
  --receiver-origin https://hookstride-staging-receiver.addochris993.workers.dev \
  --project <isolated-project-uuid> --destination <owned-destination-uuid>
# Review the dry-run plan; execution requires the two explicit flags:
# --execute --confirm-isolated-capacity --output /secure/path/capacity-results.json
```

Supply `HOOKSTRIDE_TEST_API_KEY` and `HOOKSTRIDE_TEST_RECEIPT_TOKEN` through the
test runner environment. The capacity runner uses a bounded HTTPX keepalive
pool with the environment's proxy and CA settings. A lost acceptance response
is reconciled against the private HMAC-verified receipt before it is counted
as unconfirmed. Reports identify admission HTTP failures (including
429), lost acknowledgements and unconfirmed delivery separately. HTTP errors
are admission observations, not proof that accepted events were lost.
End-to-end confirmation timings
include receipt polling and retry drain; they are not exact queue latency.
Always report workload size, duration, offered rate, observed confirmations,
throttling, receiver/hardware context and limitations with a capacity result.

## Optional off-host burst runner

`wrangler.capacity.jsonc` deploys a separate, authenticated staging-only
runner to compare measurements without the Codex HTTP proxy. Its fixed
configuration identifies the authorized dev API, project, owned destination
and receipt service; request bodies cannot select another target. Runtime
secret `RUNNER_TOKEN` is a separate random 32+ character administrative token.
There is no public read or run endpoint.

Authenticated `POST /run` accepts a random UUID `run_id`, `total` (1–400),
`rate` (1–50), and a transient `api_key` and `receipt_token`. Planned submission
duration cannot exceed 45 seconds. Credentials arrive only over TLS for that
run; they are never saved in Worker configuration, SQLite, reports or logs.
Observability logging is disabled. Never put the project key in a CLI argument
or shell history. Verify the project before any event submission.

Each ten-event batch permits five concurrent operations and at most three
receipt lookups per event. At most six batches run together. A separate
per-run Durable Object spaces grants from actual grant times: delayed batches
cannot catch up by releasing an unpaced burst. Rate state contains no keys.
Including a rate grant, each event uses at most five subrequests, so a batch
uses at most 50. Batches save only results and timing evidence for 24 hours. Repeating
the same run ID reuses completed evidence; API idempotency keys remain stable
if an interrupted batch resumes. Do not reuse an ID for different parameters.
The runner reports actual confirmed throughput including polling/drain, API
admission latency, HTTP rejections and classified runner errors. A finite
burst and a short receipt timeout cannot establish sustained capacity or
terminal event loss. Stop and reconcile unconfirmed events before escalating
load. The monitor and receiver remain separate from this optional runner.

Admission timing begins after the pacing grant, so limiter waiting is not
reported as API response latency. End-to-end rate includes generation and
receipt drain, and can be limited by this runner. Earlier batch-only results
used a target schedule that could catch up after delays; interpret those as
finite workload observations, not proof of a smooth offered rate or maximum
backend capacity. The real-runtime test deliberately delays two batches and
checks that their combined submissions remain paced.

## Bounded signed-delivery soak

`../soak_test.py` uses the same isolated-project preflight and HMAC-verifying
receiver. Its dry-run defaults to 30 minutes at 0.5 events/sec (900 events).
It permits 10–60 minutes, 0.1–1 event/sec and an explicit budget no larger than
5000. Supply the same private runner environment variables as the capacity
ramp, and an owned output path. Both `--execute` and
`--confirm-isolated-capacity` are required for live traffic.

```sh
python ../soak_test.py --api-origin https://api-dev.hookstride.com \
  --receiver-origin https://hookstride-staging-receiver.addochris993.workers.dev \
  --project <isolated-project-uuid> --destination <owned-destination-uuid> \
  --minutes 30 --rate 0.5 --event-budget 1000 --output /secure/path/soak.json
```

Results checkpoint after each ten-event batch. One schedule spans the entire
run, so later batches cannot catch up after a slow receiver. Any failed or
ambiguous admission, HTTP rejection, or missing confirmation stops further
batches for review; accepted work is allowed to drain. At most eight event
operations run together; network calls retain their existing bounded timeouts.
Do not run it from the backend host if testing that host's availability.
A completed low-rate soak demonstrates only that workload and duration, not
high-volume maximum capacity, failover or an SLA.

## Separate Standard Webhooks QA receiver (optional, dev only)

The legacy receiver and its secret/namespace are unchanged. The new
`wrangler.standard-receiver.jsonc` deploys an independent worker with its own
Durable Object binding and verifies Standard Webhooks symmetric signatures on
exact raw bytes (`webhook-id.webhook-timestamp.body`) using a `whsec_` key.
It accepts the same synthetic-only envelope/probe IDs as the legacy receiver,
checks the signed message ID agrees with the envelope ID, supports multiple
signature entries, and refuses stale, altered, non-synthetic or legacy-only
requests. Private receipt reads require the separate receipt token.

Local verification (no account mutation):

```sh
npm ci
npm test
npx wrangler deploy --dry-run --config wrangler.standard-receiver.jsonc
```

**Authorized dev operator only:** verify the intended non-production Cloudflare
account with `npx wrangler whoami` and confirm the worker name and deployment
scope before running a real deployment. Use the distinct Standard manifest
only; do not overwrite the legacy test receiver or its secrets.

```sh
npx wrangler deploy --config wrangler.standard-receiver.jsonc
# Create a Standard Webhooks HTTP destination in the commissioned Hookstride
# dev project for the new /hookstride URL. Save its one-time whsec_ secret.
# Populate a restricted temporary JSON file outside the repository with
# STANDARD_SIGNING_SECRET and a separate 32+ character RECEIPT_TOKEN.
# Do not include a Hookstride project API key, and do not commit the file.
npx wrangler secret bulk /path/to/restricted-standard-secrets.json \
  --config wrangler.standard-receiver.jsonc
```

Send a synthetic `hookstride.synthetic.delivery` event with a random 32-character
hex `probe_id` and `synthetic: true` from the authorized dev project. Confirm
the delivered event in Dashboard and authenticated `GET /receipts/<probe_id>`;
the stored receipt contains only the verified ID and attempt count, not the
body. For retry verification use `scenario: "retry_once"` and confirm the same
signed event ID survives the fresh attempt timestamp. Never send real customer
data. Keep legacy synthetic checks on the original worker.
