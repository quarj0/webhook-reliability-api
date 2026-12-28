# Dormant polling transport intake and retention acceptance

The database's HTTP-only transport constraint remains unchanged. No public
polling route, customer provisioning, role grant, or published plan entitlement
is enabled by this slice. A persisted project polling-admission epoch defaults
to absent and cannot be supplied by a customer's event request; a subsequent
trusted control-plane commissioning publisher must establish it only after
paired runtime and role acceptance.

- Both the single-event and multi-destination admission transactions select
  transport from the exact authorized project/destination. HTTP still writes
  its outbox, while a polling delivery writes a stable stream item in the same
  transaction as its accepted event and existing quota/receipt operations.
  Mixed fanout is atomic, with one accepted-event charge per existing semantics.
  The optimized grouped HTTP paths refuse polling and fall back to the
  existing per-request transaction. HTTP worker claims exclude polling.
- An immutable destination transport guard and scoped HTTP outbox and HTTP
  receiver config guards make stale binaries fail closed, rather than enqueue
  or configure polling destinations for HTTP. No HTTP project takes extra
  polling stream locks; the trusted admission epoch gates these paths.
- Owner-only contiguous-prefix polling retention respects the project's
  existing retention days. A bounded prune locks the stream, stops at the
  first unexpired position, deletes only the matching stream items/events,
  preserves compact acceptance receipts and never advances a consumer offset.
  A lagging consumer sees the existing explicit retention-gap error. This
  primitive is not scheduled or granted to runtime worker roles yet.
- Polling acceptance reuses existing event receipts and pending state until
  the transport-aware customer history/stream status contract is implemented;
  do not advertise a polling event as an HTTP delivery attempt or success.
  Poll/ack do not charge event allowance. Testing-mode simulation remains
  a separate environment workstream.

Required database test is included as a subtest of the existing mandatory
`TestDestinationTransportFoundation/mixed_transport_admission_and_retention`.
It temporarily relaxes the constraint only on the disposable database and
restores it. Exercises actual v2 API single and mixed fanout, scoped inbound
acceptance, duplicate receipts, quota exhaustion, poll/ack, immutable/old
runtime guards, ordered concurrent publication, contiguous retention and
scope isolation. Real PostgreSQL 17 local test and HTTP regression suites
passed; repeat in the hosted no-skip fixture before merging.

Remaining gates before activation: canonical control-plane stream allocation
and lifecycle API, explicit separate read/ack/management authorization roles,
transport-aware history and polling metadata display, retention scheduling with
owner-approved role grants, safe project/destination configuration publication
under mixed-version deployment, authenticated public poll and acknowledgement
routing, dashboard #970 integration with no mock fallback, and dev-mode
end-to-end acceptance. Do not remove the HTTP-only fence independently.
