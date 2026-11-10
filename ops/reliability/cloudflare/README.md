# Continuously hosted external monitor and isolated test receiver

This is a small, separate Cloudflare deployment, outside the Contabo backend
host. It uses a SQLite Durable Object, so it does not require D1 permission.
It makes no payment requests and stores no customer event payloads.

## Monitor

The monitor was deployed on 2026-11-10 to:

`https://hookstride-reliability-monitor.addochris993.workers.dev/report.json`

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
# Select the intended account through deployment environment configuration.
npm run deploy
```

The report contains only service names, states, timestamps, region context,
coverage and incident transitions. The geographic value is explicitly a
Cloudflare Durable Object **placement hint**, not measured geographic provenance.
SQLite writes are append-only at the application level, not cryptographically
tamperproof. Operator account access and storage recovery must be controlled.

Cloudflare is independent of the backend host, but shared with the website's
hosting provider. A second provider and operator-owned silence alert are still
needed to observe a Cloudflare-wide failure independently. Do not interpret
missing samples as uptime. No email/SMS recipient has been configured here.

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
test runner environment. Reports identify admission HTTP failures (including
429) separately from unconfirmed delivery. End-to-end confirmation timings
include receipt polling and retry drain; they are not exact queue latency.
Always report workload size, duration, offered rate, observed confirmations,
throttling, receiver/hardware context and limitations with a capacity result.
