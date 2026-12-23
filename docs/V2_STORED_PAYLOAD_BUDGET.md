# Bound JSONB materialization at v2 intake

Compact JSON numbers are not a bound on PostgreSQL JSONB's textual wire size.
A tiny, syntactically valid array can materialize many times its incoming size
in history reads and worker claims. The public 256 KiB compact-payload limit
is unchanged. A conservative, non-expanding estimate of numeric expansion
and JSONB separators now limits each new payload's materialization to 1 MiB,
including canonical outbound, signed inbound and projected routing payloads.
Batch input and aggregate source/fanout copies are bounded too.

Valid in-range scientific notation stays in its original compact representation
for signatures, fingerprinting, and delivery rendering. Out-of-range or
oversized materialization is invalid input (HTTP 400), before durable receipt,
workspace accounting, or delivery enqueue. Signature verification of a signed
callback remains first; no payload value is logged. The estimate does not build
expanded numbers. This is resource protection, not a plan restriction.

The disposable PostgreSQL regression proves that the former v2 route accepted
an over-budget numeric array (201), then verifies the fixed single/fanout
endpoints deny it without debiting quota or reserving an identity; a valid
within-budget same-key request succeeds. Signed inbound and batch/transform
regressions preserve supported values and deny oversized work. The existing
large-numeric delivery rendering test remains green.

This is an admission fix, not a rewrite or deletion of existing payloads.
Previously persisted oversized materialization still needs a separately tested
bounded historical read/inspection strategy; no live data is scanned or changed
by this draft.
