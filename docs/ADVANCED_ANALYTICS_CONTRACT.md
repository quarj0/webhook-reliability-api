# Advanced delivery analytics (review-only development candidate)

The additive authenticated route is `GET /control/v2/projects/{project_id}/advanced-analytics/?window=1h|24h|7d|30d`.
Default is 7d. It is limited to a real active Production project and current
workspace membership with a Team purchase or an actual approved, unexpired
Custom/Enterprise agreement. A legacy commercial feature flag cannot grant the
new paid analytics capability. Basic delivery metrics and event-level timing
diagnostics are unchanged for every plan. No public Go alias, legacy control v1
route, Testing network query or fallback to older Go history is introduced.

The control plane chooses the authoritative Django or Go history. Go uses a
private server-to-server dashboard credential bound to the exact project and
Production environment, a unique current key digest and fresh publisher
configuration. The paid plan gate is on Django, never an inferred Go retention
or browser catalog flag. Django checks membership and entitlement again before
returning the receipt and rejects unknown private response fields. Queries
select only normalized scalar metadata, not bodies, headers, destination URLs,
provider credentials or arbitrary failure messages.

## Measurement contract

* Cohort: retained funded HTTP events accepted in the selected time range.
  Polling or credit holds are excluded, not treated as failed. Invalid
  retained statuses fail closed. Current event states and prior cohort event
  states are observed at capture, not reconstructed historical snapshots.
* Attempts: persisted attempts for the cohort through capture. Retry means
  recorded attempt number greater than one. A recovered event is a delivered
  event with a successful subsequent recorded attempt.
* Latency: exact observed nearest-rank p50/p95/p99 using PostgreSQL
  percentile_disc. End-to-end elapsed acceptance to recorded successful
  completion, one sample per delivered event; dispatch duration and receiver
  response are attempt measurements. No fabricated samples: missing values
  are null, distributions with no samples have sample count zero and all
  percentiles null. Each latency distribution also includes an exact
  `histogram` array of ten ordered `{lower_ms, upper_ms, count}` bins in
  milliseconds. Lower bounds are inclusive, upper bounds exclusive:
  0–10, 10–25, 25–50, 50–100, 100–250, 250–500, 500–1000,
  1000–5000, 5000–30000, and 30000+ (upper_ms null denotes overflow).
  Counts sum to the same stage sample count; unknown timing values are
  excluded rather than counted as zero. Zero samples have all-zero bins.
  This is the actual retained distribution for current and available
  previous periods, and returned current destination/source groups.
  Old Go receipts may omit the additive field; clients must not estimate
  bins from percentiles. HTTP status count excludes attempts without a recorded
  100–599 status. Failure classification is a fixed safe taxonomy.
* Retry trend: recorded attempt completions within the current cohort, UTC
  intervals anchored to actual current start. First attempts and subsequent
  retries are distinct counts. No billable units are inferred.
* Per-resource groups: exact project-scoped destination and proven source
  UUID, not names/URLs. An unprovable, historical, or direct outbound source
  is counted separately as unattributed, never attributed to another tenant.
  The largest 100 groups by accepted count are shown; total group counts and
  unrecognized-source count remain explicit.
* Coverage: actual starts/ends/capture, current range clipped to published
  retention, previous absent unless entire previous range is within retention.
  Configured retention coverage is not proof of no historical gaps from old
  retention, migration or data deletion. Django reports the actual legacy
  pruning policy and Go reports its published retention; negotiated Custom
  retention is not inferred from an uncommissioned billing contract.

## Resource budget

Two periods combined are capped at 550,000 retained funded HTTP events and
2,000,000 persisted attempts. Exact aggregate SQL uses shared grouping sets
and array nearest-rank percentiles, fixed per-stage bucket counters from the same cohort, no sampling or per-event arrays. Histogram JSON is built only for the returned resource groups. Too-large ranges return
`503 ANALYTICS_WINDOW_TOO_LARGE`; select a shorter range, never show partial
numbers. Dedicated Go one-connection pool and single HTTP slot, local Django
single process analytics slot, 15s statement timeout and fixed 16MB query work
memory bound the query. Advanced-only transport deadline is 20s. Basic metrics/
intake pools and normal server write deadlines are not enlarged.

Measured pre-histogram local disposable PG18.7 synthetic fixture: target 500,000 combined
events (~259k current +241k prior), ~571k attempts over two 30d cohorts and a
second isolated tenant with 60k events. 24h (~17k combined) 0.41s; 7d (~121k
combined) 2.05s; 30d (500k combined) 8.57s; concurrent 30d peer 1.30s and Team
9.13s. Initial wide materialized-row implementation spilled past the fixture
disk and was replaced by narrower grouping sets; those results are *not*
production SLO or proof of unlimited Custom-volume 30d analytics. At very large
or bursty volumes use shorter windows. A durable incremental rollup/mergeable
rollup histogram (with disclosed precision, retention and freshness) is a separate
future scalability step before offering unbounded long-window analytics.
The normal 7d window is supported for the measured Team-scale cohort and
smaller windows are available; actual live capacity depends on receiver
traffic and storage.

No production schema, role grant, runtime deployment, paid plan activation
or customer query is part of this review candidate. Hosted rehearsal is
disposable PostgreSQL and GitHub-hosted only.
