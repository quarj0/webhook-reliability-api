# Destination delivery policy v1 (Release 3 backend draft)

On a commissioned HTTP fleet, circuit protection and adaptive receiver
backpressure are defaults, on every plan. A new destination starts at two
concurrent attempts, can adapt up to the existing safety ceiling of eight,
and inherits no separate request-rate cap. It still honors the normal delivery
timeout, retry schedule, entitlement and quota. A project does not need an
allowlist, commercial upgrade or a feature switch. The separate Testing
workspace is simulated; polling destinations do not send HTTP deliveries.

## API

`GET /control/v2/projects/{project_id}/destinations/{destination_id}/delivery-policy/`
returns the desired policy, applied revision and effective policy when the
same current scoped Go projection has a fresh commit receipt. It does not
claim that a receiver has processed an event, or that a paused destination
can dispatch. A scoped developer, administrator or owner can PUT a
replacement with the exact previously observed `If-Match`. A missing or
outdated value returns 428 or 412. Foreign and non-HTTP targets are not
exposed to the caller. The version-one request is:

```json
{"version":1,"concurrency":{"mode":"adaptive","max":4},"rate":{"requests":60,"period_seconds":60,"burst":3}}
```

Examples are not commercial defaults. Rate periods are one or sixty seconds
and concurrency/burst are bounded by the existing eight-per-destination
safety envelope. Token intervals are never smaller than one millisecond
(1,000 starts/sec representability ceiling), not a guaranteed dispatch rate.
Both members independently accept null to inherit. The same technical
validation applies on all current plans; there is no paid upgrade condition
for these controls. Non-integer/unknown fields are rejected rather than
coerced. Custom retry policies and pricing are not part of this contract.

A successful change returns 202 and pending revision until the existing fleet
publisher confirms the exact scoped durable Go transaction. A fresh prior
revision can remain effective while a newer revision is pending. Projection
receipt expiry, a pause or changed handoff withdraws an effective
acknowledgement. Already authorized in-flight attempts may finish; edits do
not cancel or redirect them.

## Worker authority and failure behavior

- PostgreSQL time and a per-(project, destination) GCRA clock govern starts
  across workers. Grants preserve bounded burst and reprice remaining debt on
  a rate edit. A process crash after reserving conservatively spends that slot.
- One transaction verifies the active project and bounded remaining lease,
  locks the existing dispatch row, checks receiver block/capacity/rate,
  reserves at most one half-open probe and records the permit and rate
  clock. A denial never creates a delivery attempt or consumes a new event
  charge. The worker does not hold database locks during HTTP.
- 429/503 apply bounded Retry-After to both fixed and adaptive modes. The
  existing five-failure circuit opens for at least 30 seconds, uses the prior
  bounded recovery backoff, and tests recovery only with a real signed
  delivery. An open circuit, rate limit, paused destination or stale authority
  keeps work durable and does not affect another receiver's state.
- Restricted worker roles cannot publish or alter the customer policy. The
  compatibility trigger rejects older binary claims for explicit policies
  instead of allowing an uncapped send. Do not roll back to such a binary
  after accepting custom settings. Drain current deliveries first and use a
  compatible rollback or preserve pending work and forward-fix.
- Add schema before worker deployment; in an already commissioned database
  the reviewed additive schema upgrade must also grant the *existing pinned*
  worker role SELECT on the policy relation and EXECUTE on the scoped
  authority function, like the fresh bootstrap. The fleet startup refuses an
  incompatible schema or writable policy role. This is ordinary release
  migration, not per-customer commissioning or a toggle.
- End-to-end test traffic must use disposable dev projects and HTTPS
  receivers. Do not treat fixture throughput or passing local tests as a
  production capacity commitment. Review two-replica locking, open-loop
  fairness under contention and exact cumulative lease compatibility before
  anything is deployed.

The backend draft does not change the frontend, public ingress, project
credentials, billing or production settings.
