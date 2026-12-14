# Delivery recovery and production reconciliation

PostgreSQL is authoritative for accepted events, next-attempt times, active
leases and completed attempts. Redis carries wakeups. A missing or duplicate
wake-up cannot change an event's identity, spend quota or decide its outcome.

## Incident findings

The production status endpoint reported sampled database mode. In the affected
version, that mode schedules delivery reconciliation at minutes 0 and 30
through Celery Beat, on the same queue and worker used for outbound delivery.
The old scan republishes the first batch ordered by creation time each pass,
without a publication cooldown or a share for interrupted deliveries. Joined
row locks also serialize claims on the same project and account. A healthy
heartbeat only proves that one maintenance task ran. It does not establish
when overdue events were recovered.

Coolify runs the delivery consumer with the gevent pool and prefetch multiplier
one. Late acknowledgements and worker-loss rejection remain enabled. Redis
keeps its append-only log. These reduce lost wakeups, but retain the
broker-specific redelivery window. Celery can also acknowledge failed tasks.

A worker exit or a database error after the delivery claim and before the
result commit leaves a delivering row with an expired lease. Broker
redelivery alone cannot cover this window reliably. Redis's default one-hour
visibility timeout is especially unsuitable as a recovery timer, and long ETA
retries can outlive it. The observed eight-hour ready wait exceeds even the
idle-mode sweep interval. Identifying why an individual event stayed that long
requires its lease history and worker, Redis and Beat diagnostics at that time.

The 08:18 UTC production snapshot showed 13 expired leases and no active
leases. None of the 13 had a stored 2xx. Expiries around 03:01, 03:31, 04:01
and 04:31 aligned with the half-hour cadence plus the default one-minute
lease. The failed cohort contained 36 HTTPS 404s and 638 events that timed out
waiting for response headers from one HTTPS destination. All 638 reached six
attempts with a mean duration of 10.1 seconds. Their logs do not establish
whether the receiver or a network hop stalled.

## Runtime guarantees

- The Coolify `delivery-recovery` process sweeps every five seconds by default.
  It reads PostgreSQL without depending on Beat, the worker, or previous Redis
  queue contents. This scan stays active in sampled database mode, so the
  database can remain awake. Other Beat maintenance retains its own schedule.
- Overlapping sweeps reserve eligible wakeups in a short transaction with
  `FOR UPDATE SKIP LOCKED`, then publish outside that transaction. Interrupted
  and other due work each receive a share of a batch under backlog. A confirmed
  publication has a 60-second cooldown until the worker claims it. A broker
  failure attempts to release unconfirmed reservations with bounded database
  timeouts. When a lock prevents cleanup or the recovery process dies before
  publishing, the reservation expires in 60 seconds.
- The worker locks only the event row to issue a fresh lease, and releases the
  transaction and database connection before network I/O. One live lease
  authorizes a send. A replacement lease fences results from an older worker.
  The production gevent worker has an end-to-end HTTP budget as well as a task
  time limit. The lease exceeds both limits by a margin. A forced kill can
  leave an expired lease, which becomes eligible on the next healthy sweep.
- A retryable receiver outcome stores its next due time in PostgreSQL. Redis
  no longer holds long countdown tasks for these retries. Brokers and workers
  returning after an outage can deliver overdue events using the same event
  identity and the existing body and signing contract.
- A completed attempt, attempt count, event outcome and usage update commit
  together. A failed result commit and a missing worker acknowledgement leave
  the event eligible for recovery. Redis failures, abandoned leases, unavailable
  signing keys, failed TCP connections to the configured proxy and confirmed
  local HTTP pool failures do not spend receiver retries. A proxy CONNECT failure without a policy denial remains pending
  and is logged separately because its cause may require proxy evidence.
- HTTP 2xx response headers acknowledge delivery. Preview-body errors do not
  turn that acknowledgement into a retry. Existing 2xx history or a stored
  delivery timestamp prevents an automatic resend for a stale inconsistent
  event. A historical terminal failure stays intact for review. If the receiver
  acknowledges but the worker dies before committing the receipt, it can get
  the same `X-Webhook-Id` again. Receivers should deduplicate that ID.
- Delayed work stays visible. The dashboard shows active attempts separately
  from expired leases, and shows pending work independently of broker counts.
  Terminal success uses delivered plus failed events as its denominator.

## Operator checks

Before deployment, the read-only SQL report runs against the previous schema.
Set the project UUID in the script, then use the operator's existing PostgreSQL
connection or SQL editor.

```sh
psql -X -v ON_ERROR_STOP=1 -f ops/reliability/production_delivery_diagnostics.sql
```

On the repaired version, the project-scoped command is read-only by default.
Its 24-hour failure cohort uses the event acceptance time, matching the
dashboard. It prints counts, event IDs and coarse classifications without
returning payloads, endpoints, authentication headers or exception messages.

```sh
python manage.py reconcile_deliveries --project "$PROJECT_ID"
python manage.py reconcile_deliveries --project "$PROJECT_ID" --publish-due
```

Use `--publish-due` only for an operator-triggered sweep. It applies the same
reservation and worker lease checks as automatic recovery. It cannot resend a
terminal event or an actively leased event. It does not delete or reset
records. A `transport_or_unknown` result needs receiver or proxy evidence.
An HTTP response is evidence of rejection or acknowledgement, and a plaintext
HTTP proxy response may also need correlation before attributing it to a
destination. For a historical terminal failure with no recorded
acknowledgement, confirm receiver state before any deliberate replay.

Compare the report with the Redis delivery queue depth and unacknowledged
count at the same time. For the default Redis database and Celery queue, the
read-only commands are `LLEN celery`, `HLEN unacked` and
`ZCARD unacked_index`. A Redis count can include unrelated Celery work and
multiple wakeups for one event. Do not infer delivery success from these
counts. Check whether the original worker was terminated or restarting,
whether Beat published the recovery task, and whether PostgreSQL or Redis
was unreachable around the lease timestamp.

Monitor `/status/` for the independent recovery heartbeat in Coolify. Alert on
repeated `delivery_recovery_sweep_failed`, `delivery_recovery_publish_failed`,
`delivery_recovery_cleanup_failed` and `delivery_database_failed` logs.
Check `oldest_wait_seconds` in `delivery_recovery_published` events. Follow
`interrupted_delivery_reclaimed` and `delivery_receipt_reconciled` for
recovery evidence. Compare wait times and retry budgets before and after a
deployment. The five-second sweep applies once work is eligible and the
database and broker are available. Worker backlog still affects dispatch time.

## Go data plane requirements

Keep recovery tied to persisted work and independent of a notification broker.
Use a bounded, expiring claim with a fencing token and short transactions on
both sides of network I/O. Keep the event ID and signing contract stable
across recovery. Count only persisted receiver outcomes against receiver retry
budgets, and treat recorded 2xx headers as an acknowledgement. Measure due
queue age, internal processing and receiver response time independently.
Verify recovery after a real worker kill, a lost result commit, temporary
database unavailability and queue congestion with multiple tenants. Publish
stale-lease age and recovery health as production readiness signals.

Use separate connection, concurrency and memory budgets for future live
forwarding and tunnel endpoints. Forwarding a live stream or producing a
redirect or static response must preserve the durability contract for any
webhook event the service acknowledges as accepted.
