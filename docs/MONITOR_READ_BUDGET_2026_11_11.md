# Independent monitor read-budget incident — 2026-11-11

At 22:34 UTC a live check observed HTTP 500 / Cloudflare error 1101 from
both the independent monitor report and `/fresh`. A live Worker trace confirmed
`Exceeded allowed rows read in Durable Objects free tier.` The staging API's
health endpoint still returned 200. This is a monitor-storage incident, not
evidence that webhook delivery failed. The first failure time is unknown.

The old freshness handler calculated a complete 30-day report on every request.
The slot existence, retention and latest-observation queries also lacked
appropriate indexes. Repeated regional freshness probes compounded those reads.

The repair adds slot/time indexes, daily history aggregates and a report cache
for each five-minute slot. Freshness reads only the indexed latest observation.
Daily totals preserve exact rolling boundaries using raw samples for partial
days; old observations are backfilled once without overwriting their evidence.
Duplicate observations cannot increase totals. Storage errors return 503 with
`no-store`, so an alert provider continues to see an unavailable monitor.

Validation includes exact comparisons with raw SQLite counts across 1/7/30-day
windows, missing/unknown/future samples, duplicate records, repeat upgrades,
index query plans, and a real Worker-runtime test with 90 days of samples for
four services. The runtime test bounds three history reports below 12,000 row
reads, repeated reports at zero extra SQL reads, and 100 freshness requests
at no more than 100 row reads. It also simulates storage failure for GET/HEAD.
The test fixture is not imported by any deployment entry point.

Deploying a query fix cannot reset an already exhausted account allowance.
Do not claim recovery until `/fresh` and the report succeed again and a new
scheduled observation is persisted. Preserve the missing interval as unknown;
do not reset or replace the Durable Object. No paid-plan upgrade is requested.
Better Stack remains the independent alert provider. The operator confirmed
receipt of the real incident email at `support@hookstride.com`; no email time or
incident ID was supplied, so detection latency is not established. Recovery mail
and resumed monitor samples have not been verified for this incident.

The repair is deployed as Worker version
`3cbb28c3-d0f9-4011-ac6b-6b141c3661d0`, preserving the existing Durable Object.
Subsequent live checks still return the intended uncached 503 while account
storage access remains blocked. The owned synthetic receiver in the same
account also returns error 1101; its specific exception has not been separately
traced. A post-deployment staging event was accepted and is pending retries
after receiver HTTP 500 responses, with no successful receipt yet.

## Recovery observed on 2026-11-12

At 05:47 UTC the monitor report and freshness endpoint returned 200 again,
with a persisted 05:45 sample. The report retained at least the earlier 195
observations per service; missing slots remained unknown and the 30-day
availability percentage remained null below the required coverage.

At 05:48 UTC, the original staging event was stored as delivered and its
HMAC-verified receiver receipt matched. Five worker attempts recorded four
receiver HTTP 500 responses followed by 200. No replacement event was submitted.
This verifies retry recovery for this isolated event, not a production RTO.
The first storage-recovery and delivery times were not measured. Better Stack's
real recovery email is not yet operator-confirmed. See the
[redacted recovery evidence](../ops/reliability/evidence/monitor-recovery-2026-11-12.json).
