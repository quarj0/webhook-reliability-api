# Restricted production outbound v2 contract (review-only)

The live production role is execute-only; the old six-argument function,
admission and exact 13-routine readiness remain unchanged. This candidate
does not install or grant anything in production or change public routes.

The dormant functions use session identity, the exact commissioned project,
workspace, handoff and allocation/grant epoch, worker login, active timed key
scope and current grant. The three explicit outbound intentions are live,
manual replay of a same-project terminal event, and a scoped destination test
with a fixed synthetic payload and distinct receipt namespace. A delegated
destination-test credential cannot accept arbitrary user payloads; neither
a broad legacy key nor a write-only key obtains this delegated scope.
A replay-only key does not read payload/history. Failed batches, foreign
destinations, expired or revoked credentials and conflicting receipt keys
fail without charge. Existing live/replay receipt namespace is retained, so
funded duplicate retries across versions do not create a new event.

Negotiated held admission requires explicit live intent plus a stable key,
normal quota denial, a current exhausted commissioned grant, bounded storage
and a current worker/contract lease. The exact staged hold lifecycle SQL
from DEV 9609fcd (unaltered byte-for-byte) is used only by the disposable
PG fixture; no production bootstrap, schema expansion, worker permission
or lease activation is wired. The isolated test enables a synthetic lease,
asserts no charge/outbox while held, stable duplicate receipt, then exactly
one funded charge/outbox after replenishment. Replay/test and unnegotiated
exhaustion never reserve a hold. The existing main trigger meters current
event-count terms, not newly agreed payload-unit pricing. Legacy receipt
details and readiness signatures remain exact.

This draft's metadata check verifies precisely the legacy 13 functions
plus 3 versioned outbound wrappers, original owner and revoked PUBLIC
execute; it deliberately fails old readiness while temporary candidate
grants are present. The fixture removes them and rolls back all changes.
No role may directly read/modify event or hold tables via API authority.

Before activation: compose scoped configuration publisher and other v2
contracts, actual raw request size/receipt/status and rate-admission Go
adapter, full exact v2 readiness inventory, separate Dashboard/Testing
authorization and server budget, and preserve old responses. Held admission
must remain disabled until a reviewed commissioned worker lifecycle,
priority metering and cross-version held-receipt handling are integrated.
Synthetic fixture worker lease is not actual readiness. No paid terms,
polling transport, mTLS, route or production write is enabled here.
