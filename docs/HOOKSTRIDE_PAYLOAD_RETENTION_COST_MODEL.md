# Versioned payload units and retention economics (review only)

This draft does not switch the payable meter, change a customer's balance,
publish a new offer, shorten a retention window, or change signing bytes.

## Candidate unit contract

* Maximum supported logical payload: 256 KiB (262,144 bytes). Keep the
  existing route-specific request/envelope/transform budgets; local
  forwarding has a separate 64 KiB encoded-envelope limit.
* Proposed commercial policy ID: `payload-64kib-v1`: one credit for each
  started 64 KiB of **uncompressed** accepted payload; minimum one and
  maximum four. A 65,536-byte payload uses one, 65,537 uses two,
  131,073 uses three and 196,609 through 262,144 use four.
* Existing purchased terms remain `event-v1`: one credit per existing
  billable unit. Do not migrate, re-debit or reinterpret old receipts,
  existing contracts or prepaid credits. The helpers in Go and Django are
  pure review-only calculations; they are not called from live quota code.
* Future activation requires a versioned offer, explicit acceptance,
  an authoritative immutable entitlement and atomic debit/publication.
  Re-use the accepted receipt on an exact retry without a second debit.
  Compression ratio, retries, internal envelope metadata and storage bytes do
  not define a customer charge.
* Proposed measurement at a **new** acceptance: for outbound count the
  validated uncompressed canonical JSON payload associated with each existing
  billable item; for incoming single notifications measure the authenticated
  uncompressed original body before routing or transformation. Existing
  inbound billing counts accepted notifications, not route copies. Batch
  providers require provider-specific evidence for each authenticated
  notification's uncompressed size; do not calculate it from normalized
  historical rows or reserialized signatures. Missing evidence blocks
  commissioning that provider under this policy. Manual replay must preserve
  applicable existing offer terms; automatic retry/replay does not create a
  new billable event. There is no new per-route charge here.

Provider-specific batch semantics, future charge allocation on replay, mixed
legacy/new credit consumption, sizes, fan-out and retained-byte budgets must
be reconciled in the eventual versioned payable admission implementation.
An accepted historical record cannot retroactively acquire size units.

## Native at-rest compression

PostgreSQL already uses TOAST. Explicitly prefer native LZ4 on the Go event
payload and Django event, ingress payload and attempt request/response body
columns when the server supports it, leaving default native compression
otherwise. This is metadata-only for future writes, not a table rewrite.
Existing PGLZ tuples remain readable. No gzip wrapper, additional payload
copy, external object storage, lossy truncation, altered JSONB queries or
change to actual HMAC render bytes. PostgreSQL may keep incompressible
values uncompressed and small values inline. Physical byte sizes are not
used for commercial units.

Disposable PostgreSQL 18.7 synthetic comparison: 100 rows per shape. A
227,559-byte highly repetitive JSONB text payload averaged 2,743 bytes with
PGLZ and 1,038 with LZ4; a repetitive 11,131-byte payload averaged 302 and
216 bytes respectively. The 249,554-byte high-entropy fixture averaged
249,566 physical datum bytes for either method (uncompressed). Across all
300 rows, `pg_total_relation_size` was 26,615,808 bytes with PGLZ and
26,312,704 bytes with LZ4; all 300 JSONB equality checks matched. These
figures are synthetic, not a real customer traffic distribution, and not a
storage savings or throughput guarantee. MVCC, TOAST tables/indexes, ordinary
indexes, attempts, WAL, backups and replicas contribute additional costs.

## Bounded retention drains

The old Go HTTP sweep caps one transaction at 250 expired events and runs
only once per hour, a theoretical 180,000 events per 30-day month/project
even with an instantly completing sweep. That cannot keep up with 250,000
Team events/month or higher-volume Custom traffic. Keep the original
transaction eligibility and owner/project/epoch checks, pending/outbox and
last-attempt guards, polling lease cleanup and compact dedupe receipts.
Use a five-minute interval, a bounded per-page fair round-robin of at most
eight transactions per full-result project, five-second transaction
timeouts, and stop when no full event/receipt result remains; no retry
after an error in the same cycle. Quiet tenants get a turn before busy
tenants receive another. Theoretical HTTP maximum is 2,000 rows per cycle
per busy project (17.28M/month if cycles take negligible time); actual
capacity depends on contention, tenant count, row/index/WAL cost and
available database I/O. Nothing deletes nonexpired or still-active rows
earlier. This is not a throughput SLA, and separate receipt/notice/polling
and expired-credit hold cleanup limits still require measurement.

## Capacity sizing and release gates

Use a 30-day planning period **and** the actual paid retention period to
model logical payload volume. At 64 KiB per credit and one retained copy,
250k Team units/month with 90 days are up to 49.152 GB decimal (45.78 GiB),
1M Custom units/month with 90 days up to 196.608 GB (183.11 GiB), and 10M
units/month up to 1.966 TB (1.79 TiB). These are steady-state logical
upper envelopes, not maximum retained database sizes. For inbound fan-out
multiply by actual routed payload copies (maximum existing fan-out 25,
transforms may amplify input), add separately measured attempt storage,
metadata, data still pending, dedup receipts, indexes and backups. Legacy
event units may reach 256 KiB each, so size the legacy cohort at its own
terms. Do not promise an assumed compression discount or unlimited fan-out.

Measure actual physical footprint per cohort via bounded synthetic
load/retention sweeps and scoped, privacy-safe aggregates of row counts,
logical bytes, physical stored payload bytes, index and total relation
size, WAL generation and backup storage; avoid fleet-wide scans of raw
customer body data and avoid logging content. Compare worst-case high
entropy, transformed fan-out, retries, pending jobs, polling and retention
catch-up against production-representative PostgreSQL limits.
Operational alerts should preempt capacity exhaustion based on storage
headroom, oldest eligible backlog, database I/O, CPU, vacuum lag and
acceptance/delivery p95/p99. Do not treat a delete as immediate disk-space
reclamation. Enforce commercial capacity limits only using approved
versioned, scoped contracts and explicit retryable admission or negotiated
capacity expansion; do not silently discard already accepted data or
charge customers for storage after an offer has been purchased.

This change requires review and staging proof before actual deployment.
Existing public/backend review work, especially #1191–1193 historical
payload budget and receipt compatibility, remains a separate dependency.
