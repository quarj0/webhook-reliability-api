# Ops Go allowance evidence

`GET /internal/operator/workspaces/?view=go_allowance&workspace=<uuid>`
returns the current UTC month's source-side reservation for exactly one
workspace. It uses the existing private staff authentication and no-store
policy. It performs no provider or Go database request and exposes neither
the bound target identity nor subscription or per-project details.

A reservation can include additional Flex units held at the source but not
yet installed on the target. The response therefore keeps the source amount,
timestamped observed consumption, and settled consumption separate. A
missing reservation or observation is null, not zero. A recorded Go project,
bound target, or a prior usage observation does not confirm live capacity;
`liveAvailableUnits` stays null and `liveQuotaConfirmed` stays false.

A safe capacity change needs a durable supervisor request with an exact
workspace, idempotency key and current entitlement. Its publisher must
reuse the pinned target/allocated project set and the existing escrow
guards. It must persist target-confirmed capacity separately from source
reservation and resolve uncertain publication without making credits
available twice. The read requires no publisher permissions; the existing
Ops mutations still refuse Go-owned workspaces.

The existing pinned Go reconciliation now records `lastConfirmedPublication`
only after it verifies both the target grant identity and matching usage
counters. The latest confirmed target units and their own timestamp are
independent of the source reservation. A failed or lagging top-up does not
overwrite them; settlement preserves them as historical evidence and does
not change that timestamp. Older observations cannot overwrite newer
evidence. Existing rows are not backfilled. This introduces no extra target
queries, target privileges, allowance changes or live balance claims.
