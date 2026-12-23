# Historical JSONB payload materialization safety

This review-only backend draft depends on the new-admission guard. Previously
accepted oversized materialization is preserved unchanged. Before reading a
stored payload, the database estimates its textual size while visiting
containers and one scalar at a time; it never renders the entire oversized
JSONB value to decide whether it is too big. The helper is immutable, pure,
invoker-scoped and reads no relations or credentials. It also rejects
overdeep trees (128 levels), and rejects a detoasted internal value above 4 MiB
before serialization. New admission shares the depth bound. The existing Go
compact input limit is unchanged.

- Owner/project-scoped event detail and detailed export return the event's
  actual metadata, omitting the payload only when unavailable and setting
  `payload_available: false` and `payload_unavailable_reason`. Preview
  omission retains the existing 4 KiB semantics. JSON export stops at the
  existing encoded budget in bounded groups instead of adjudicating all rows
  up front.
- The private Django adapter preserves absence and the reason; numeric
  values that cannot be faithfully represented by its JSON decoder are also
  marked unavailable rather than silently converted to infinity, zero, or null.
- A worker claiming an unsafe historical event records an explicitly named
  terminal **preparation** failure (`stored_payload_budget`), without dialing
  a receiver or fabricating status/timing. It retains the stored event
  payload; a healthy next delivery is unaffected. Replay returns a definitive
  409 (no new debit/receipt); bulk replies retain the per-item reason.
- Polling returns the safe ordered prefix before a blocked item. If the
  first available item cannot be materialized, an explicit 409 is returned
  and no lease/cursor advances. The legacy cursor primitive is protected too.
  The existing batch budget is applied only to the limited candidate window.

Require the normal reviewed schema initialization before deploying a binary
that calls the pure helper. No historical rows are rewritten or purged, no
customer data is inspected, and no live deployment or commercial action is
part of this draft. The stacked historical-receipt follow-up now confirms
an exact previously accepted over-budget retransmission using a read-only
receipt lookup. New over-budget input remains rejected. Authorization,
fingerprint, scope, and the complete signed batch must all match; no new
receipt, quota debit or outbox write occurs.

Disposable PostgreSQL fixtures verify exact text sizing, protected historical
detail/export/replay, a terminal preparation failure with no HTTP request,
subsequent healthy signed TLS delivery, and polling with no phantom lease or
cursor advance. They also verify the existing role fences and valid large
scientific notation. Local measured SQL guard time was about 145 ms for the
deliberately adversarial 130,001-integer shallow array, ~1.5 ms end-to-end for
a 128 KiB string and ~2.9 ms for one 1 KiB fixture query including round-trip;
these are not production latency guarantees.
