# Independent reliability evidence (operator runbook)

This is an **operator-only deployment guide**, not a claim that monitoring has
already been deployed. Tracking issue: #166. The monitor cannot create a valid
uptime record unless it runs independently **outside the Contabo backend
server**, on a provider failure domain separate from the API and worker. Running
it from the same VPS or using the self-hosted Contabo GitHub Actions runner
does **not** qualify.

No payment integrations, customer destinations, customer payloads, or real
production API credentials are needed. Do not put credentials in command-line
arguments, git, CI logs, or the public report.

## What is measured

`monitor.py` (Python 3.14, stdlib only) checks four public HTTPS endpoints:

| Check | Endpoint | Success |
| --- | --- | --- |
| Website | `GET https://hookstride.com/` | HTTP 200 |
| API edge | `GET $API_ORIGIN/health/` | HTTP 200, `status=ok` |
| API readiness | `GET $API_ORIGIN/ready/` | HTTP 200, `status=ready` |
| Delivery pipeline | `GET $API_ORIGIN/status/` | HTTP 200, `status=operational` |

The last check reads the service's own worker-heartbeat signal. This is an
**external query to an internal health signal**, not independent delivery proof.
Only the separate synthetic receipt described below tests delivery end-to-end.

Run every **5 minutes**, in one fixed named geographic region. Each check
writes a single row for its time slot. A second scheduler invocation cannot
overwrite the first observation. Two consecutive failed slots open an incident;
two consecutive successful slots resolve it. Missing/unknown slots neither open
nor resolve an incident.

SQLite check history is append-only at the application level (not cryptographically
tamperproof). `incident_events` stores separate open/resolve transitions rather
than silently updating history. Keep database backups and restrict filesystem
access. Historical corrections require an audited operator procedure; never
rewrite old samples to make availability look better.

## Install off-host

Install Python 3.14 on an **independent** small host / remote scheduler with
persistent storage and outbound HTTPS. Copy the three scripts from
`ops/reliability/` (monitor.py, receiver.py, synthetic.py) and optionally
load_test.py. No dependency install is needed for ordinary checks.

```bash
install -d -m 700 /var/lib/hookstride-monitor
# Set API_ORIGIN to the VERIFIED live API origin, never guessed from dev.
python3 monitor.py check \
  --db /var/lib/hookstride-monitor/history.sqlite3 \
  --frontend-origin https://hookstride.com \
  --api-origin "$API_ORIGIN" \
  --region external-region-a
```

Configure a scheduler on the **independent** machine:

```cron
*/5 * * * * /usr/bin/python3 /opt/hookstride-monitor/monitor.py check --db /var/lib/hookstride-monitor/history.sqlite3 --frontend-origin https://hookstride.com --api-origin YOUR_VERIFIED_HTTPS_API_ORIGIN --region external-region-a >/dev/null
```

Replace the API placeholder before scheduling. Use HTTPS with certificate
verification; redirects are never treated as success. Store the monitor DB
under an owner-only account and filesystem, and arrange independent alerting
when the scheduler itself stops (otherwise its samples become **missing**).
Use a lock if your scheduler can start more than one instance.

Generate the sanitized JSON report:

```bash
python3 monitor.py report --db /var/lib/hookstride-monitor/history.sqlite3 \
  --days 30 --output /var/www/status/incident-history.json

# Weekly cleanup: 90-day checks, 365-day resolved incident history
python3 monitor.py prune --db /var/lib/hookstride-monitor/history.sqlite3 \
  --retain-days 90 --incident-retain-days 365
```

Serve **only the report JSON** over public HTTPS from an independently hosted
static directory with strict TLS. Never serve the SQLite DB, operator logs or
script environment. The report contains no target hostnames, URLs, customer
records, tokens, response bodies or webhook payloads. Restrict public
directory listing. Configure `Cache-Control` with a short max age, and display
generated_at to make stale reports obvious.

### Availability definition

Each service uses an explicitly fixed 300-second UTC slot. For a 1-, 7- or
30-day window:
- Expected = number of slots in that window, including missing slots.
- Observed = up + down slots; missing and unknown are excluded.
- Coverage = observed / expected.
- Observed availability = up / observed, **only once coverage >=95%**.
- Without 95% coverage, output `availability_percent: null`, never 100%.
- A service's current state is `unknown` if no sample was recorded in the
  current or immediately previous slot.
- Maintenance has no special exclusion. Planned work still counts as down
  while a probe is recorded. Time boundaries are UTC.
- A 30-day figure cannot be responsibly published immediately after installing
  the monitor. No historical availability or SLA is claimed before evidence exists.

The public /status page remains a **point-in-time** status check until the
external report is deployed and integrated.

## Synthetic end-to-end probe (explicit opt-in)

Create a **separate staging project**, API key and disposable HTTPS destination.
Never reuse customer destinations or production payments. Place
`receiver.py` on the independent host behind an HTTPS reverse proxy, with
its bind address staying loopback. Configure two different **random 32+ character
test-only secrets**, preferably through a secrets manager:

- `HOOKSTRIDE_TEST_DESTINATION_SECRET` – signing secret shown only once when
  creating the disposable Hookstride destination.
- `HOOKSTRIDE_TEST_RECEIPT_TOKEN` – separate random token used by the probe
  to read the receiver's receipt. Do not expose this URL/token to browsers.
- `HOOKSTRIDE_TEST_API_KEY` – separate project-scoped staging API key, available
  only to the synthetic sender (NOT to the receiving service).

Example receiver start (secrets are supplied through the service environment):

```bash
python3 receiver.py --db /var/lib/hookstride-monitor/receipts.sqlite3 \
  --bind 127.0.0.1 --port 8765
```

Route `POST /hookstride` and `GET /receipts/<probe-id>` through a protected
HTTPS reverse proxy to the loopback service. Rate-limit both paths. Set the
disposable Hookstride destination URL to `https://YOUR_TEST_RECEIVER/hookstride`.
Update the receiver secret securely whenever the destination secret rotates.

To submit **one** synthetic event, first preview the command:

```bash
python3 synthetic.py --api-origin "$STAGING_API_ORIGIN" \
  --receiver-origin "$TEST_RECEIVER_ORIGIN" \
  --destination "$TEST_DESTINATION_UUID"
```

Both synthetic and bounded load CLI probes require the Go v2 runtime by default.
They do not submit to legacy Django intake. The `--require-go` option is retained
for existing operator commands.

Then run with `--execute --confirm-test-project`. This consumes one staging
test event allowance. The receiver validates raw-body HMAC, timestamp,
event-type and event-ID headers, and writes only the random probe ID plus event
ID, never event payloads or credentials. The sender reads the receipt via the
separate token and verifies the returned event ID matches the accepted API
event. A timeout is `unknown/pending`, not a permanent delivery failure,
because a normal retry may finish later. Store the result with the external
monitor's own audit records before using it as independent proof.

## Safe bounded load/acceptance experiment

`load_test.py` refuses API origins that do not look like staging/dev,
limits a run to **100 events**, **8 concurrent workers** and **2 sends/sec**,
requires both `--execute` and `--confirm-test-only`, and uses the same
disposable signed receiver. It reports externally observed end-to-end
acceptance/confirmation and p50/p95 elapsed time; this includes receipt polling.

```bash
python3 load_test.py --api-origin "$STAGING_API_ORIGIN" \
  --receiver-origin "$TEST_RECEIVER_ORIGIN" \
  --destination "$TEST_DESTINATION_UUID" \
  --total 20 --concurrency 2 --rate 1
# After confirming the TEST project, add:
# --execute --confirm-test-only --output staging-results.json
```

Never run synthetic or load tests against production or third-party/customer
receivers. Do not publish throughput or capacity claims without a captured
dated report describing hardware, region, payload size, worker capacity,
receiver behavior and test limitations.

## Operational acceptance checklist

- [ ] Independent probe is really running outside the backend VPS.
- [ ] External hostname, TLS/certificate and API origin are manually verified.
- [ ] Clock is synchronized and the declared region is accurate.
- [ ] Two missed or failed slots and two recovery slots produce the correct
      incident transitions, with no falsified success.
- [ ] External failure alert is configured for the operator, including monitor
      silence/failure. Operator contacts and incident response are verified.
- [ ] Public report is accessible without exposing DB, secrets, internals or PII.
- [ ] Synthetic receiver verifies signed live staging deliveries end-to-end.
- [ ] Stale, malformed and mismatched signatures return non-2xx.
- [ ] Controlled staging benchmark results are captured and reviewed.
- [ ] Backups, retention, incident corrections and monitoring ownership are set.
- [ ] Only after sustained, complete evidence should public historical
      availability be shown; never publish invented SLA numbers.
