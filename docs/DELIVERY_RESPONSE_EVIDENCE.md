# Receiver response diagnostics (Go v2 review candidate)

The Delivery Inspector already returns the accepted event payload and scoped
attempt/status/header evidence. Go previously discarded the receiver body
and always emitted an empty response body, even for a real HTTP error.

This candidate does **not** persist arbitrary receiver responses. It consumes
at most the existing 4,096-byte small-response drain, within the same request
deadline and with no additional network read or request. It retains only a
fixed protocol vocabulary in recognized JSON diagnostic fields, booleans and
HTTP-like numeric codes (100–599), or a recognized short plain-text status.
Other field names are omitted; unknown values of known fields are redacted.
Receiver-supplied body status/code is not the authoritative HTTP status; the
attempt's status code remains the actual response status. No arbitrary text,
URLs, nested objects, tokens, identifiers or credentials are retained. No body
content is searchable.

The existing bounded detail/export response carries `response_body` (a safe
structured excerpt, not the raw body) and nullable `response_body_state`:

- `redacted_json`, `safe_text`: fixed-vocabulary observed excerpt.
- `empty`: a completed response yielded no body bytes.
- `over_budget`: the original drain consumed its full 4 KiB budget without
  another read; completeness is unknown, so no excerpt is retained.
- `unreadable`: body read failed; no partial excerpt is retained.
- `unsupported_content`, `invalid_json`, `redacted`: unsupported content,
  malformed/ambiguous JSON, or no safe recognized content; no raw fallback.
- null: no recorded response evidence (including historical attempts,
  transport failures and unsupported nonstandard HTTP codes). Never invent
  an empty response or a successful receiver response.

The schema adds nullable attempt columns with fixed-vocabulary CHECK
constraints (NOT VALID avoids a table scan at schema installation; every
subsequent row write must pass). Install the reviewed additive schema before
running a new worker or reader; older writer explicit-column inserts keep
both fields null. Same project/destination/event authority, receipt,
retry/classification, quota, retention and export budgets remain unchanged.
The Go direct detail and export revalidate the stored vocabulary and state, including malformed historical evidence predating a constraint. The
Django bridge independently validates the excerpt's fixed vocabulary and
state, rejecting malformed/mixed-version evidence rather than forwarding it.
Existing event retention deletes the diagnostic with its attempt, preserving
the compact acceptance receipt as before. No new feature flag, entitlement,
provider, frontend, network destination, or deployment is introduced.

An isolated canonical HTTPS acceptance and signed TLS receiver regression
exercises actual HTTP 429-to-200 recovery and permanent 400, exact scoped
public/private v2 detail/export, graph bucket totals and p95/recovery queue
metrics, an INSERT-only PostgreSQL fixture login rejecting unsafe writes,
schema reruns and rollback-only old-column-shape migration, and retention
removing both attempts and excerpts. Focused unit and Django bridge tests
cover duplicate/trailing/malformed JSON, partial reads, the exact byte budget,
compressed/unsupported types, old rows and fake evidence.

For dashboard reconnection, keep accepted payload, observed request signing,
outbound request header evidence, receiver body preview, receiver HTTP status,
and connection phase evidence distinctly labeled. Never portray redacted or
historical evidence as a raw body. The existing any-attempt HTTP status search
must also remain distinct from the latest-attempt filter proposed in #940.
