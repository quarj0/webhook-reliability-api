# Restricted timing/history v2 — review-only forward contract

Based on exact live-main source bab9ce489390120bca35f9a77ac869ddfe8aed57.
This draft is **not** imported by the normal Go bootstrap, production schema
init or legacy HTTP adapter. The new Go helper is deliberately not wired into any route. It must not be run manually on a live database. Its
isolated PG18 rehearsal runs the exact main schema and role bootstrap first,
then the fixture, draft and assertions in a single rolled-back transaction.

The separate dormant Go adapter uses the same restricted login and exact v2
readiness, a read-only repeatable snapshot and two-second maximum context.
Detailed exports fetch at most eight identifiers per query, verify whole-batch
row cardinality, exact ordered IDs and matching JSON record IDs before adding
anything, retain the existing strict encoded 2 MiB wire budget, and stop before
any further sensitive query on cancellation or truncation. Existing HTTP
routes and legacy export code remain untouched. A separate disposable PG18
job uses the real restricted login to verify 17 ordered records, foreign
and non-dashboard rejection, 40 large payload truncation, summary-only
output and direct timing table denial; fixtures never touch live data.

The four additive nullable, nonnegative microsecond fields match staged
delivery telemetry. Historical or unobserved trace components remain null
rather than false zero; milliseconds are precise fractions when known. Old
worker INSERT statements remain valid before and after expansion. New readers
use two versioned functions whose signatures preserve legacy response shape,
exact scoped-key identity and project, configuration/key expiry, Production
scope, explicit dashboard-only export checks, bounded list offset/export,
and tuple-scoped outbox timing. Malformed UUIDs are never cast, lists enforce
bounded valid status/origin/search/time/HTTP filters, and detail ID arrays are
one-dimensional, non-null and bounded. Unknown historical internal-error text
is reduced to `unknown`; invalid HTTP status values become null. Detail attempts are capped at the newest 100;
the historical delivered timestamp is preserved. Response bodies stay
suppressed; no new credentials, request payload formats, held/polling or
commercial semantics are introduced. Legacy functions are unchanged.

The readiness transition explicitly permits only exact legacy 13 restricted
definer routines, or that complete set plus **both** new history wrappers.
Partial, unknown, PUBLIC-executable or incorrect-owner/search-path authority,
direct table or additional column permissions remain unready. The new
binary must require `api_contract_ready_v2()` before selecting either new
wrapper; old `api_contract_ready()` accepts the complete old or complete new
inventory for compatibility. New history definer grants are made only in the
fixture. Actual activation requires a separately reviewed, exact locked
forward Go SQL authority phase, then an exact immutable new HTTP/worker
adapter with the scope/rate/response budget preserved. No wider role grant
or direct API table access is needed or authorized here.

The local and hosted fixture uses existing exact main bootstrap, actual
restricted API and worker sessions, no production connection. It verifies
old worker inserts before/after adding columns, new observed insert, negative
timing rejection, precision/null, credential-derived scope and lease bounds, duplicate
credential rejection, foreign ID/mismatched outbox exclusion, export
authorization, legacy response compatibility, full/partial readiness and
unexpected definer/direct column permission denial. Temporary future
scoped-key/Testing constraints are altered only in the fixture and rolled
back. Production activation of Testing/scoped keys remains separately
reviewed.

Remaining parity phases remain explicit: #1270 comprehensive held/polling/
evidence history; #1276 negotiated held/intake/replay/test authority; #1268
mixed-source publisher scope; actual scoped key/polling/mTLS publication,
worker lease lifecycle, payload-unit metering, and authorized runtime adapters.
This stage is timing/history only. It does not claim those features are
merged, deployed, or enabled.
