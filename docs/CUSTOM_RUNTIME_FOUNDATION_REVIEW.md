# Dormant Custom runtime foundation (review only)

This is a separate dependent source checkpoint. It does not authorize payment,
enable a feature, grant runtime roles, apply schema remotely, publish a period,
or select a Go route. The checkout, activation and live paid-period readiness
helpers return false by design. Only the disposable test temporarily stubs
activation readiness.

The verified purchase remains pending without altering Free admission or its
clock. A distinct immutable source reservation binds exact workspace, pending
period, actual target UUID, project IDs, commercial terms and runtime manifest.
The temporary owner-only target preparation is non-admitting. It cannot
change an old grant. In the supported same-PostgreSQL-database model the final
transaction takes the existing Go workspace advisory lock and source workspace
lock, verifies exact current commercial eligibility and target preparation,
seals/reconciles old Free source and target counters, creates the exact paid
30-day contract/clock, scoped target grant and source activation receipt.
Any failure rolls all of that back. Pending payment alone never fences Free.

New grants cannot overlap another unsealed Custom or legacy calendar grant.
The immutable source reservation can't be deleted until reconciled, and the
source history migrations refuse destructive rollback when records exist.
Source-only clock stamps are not sufficient evidence for paid receipt status;
the exact target grant witness is independently compared. Prior expired
self-service contracts and any historical Custom purchase are deliberately
blocked for new purchase/erasure until a real financial reconciliation
witness is implemented. The dormant guard refuses an initial source-only
settlement stamp; a refund marks a source seal request only. Full target/charge
reconciliation remains work. Existing source/target schema are
not installed into a normal runtime by this branch.

**Topology:** This prototype is deliberately fail-closed if the Go target
identity is not present in the same actual Django PostgreSQL connection.
Current staging has a separate Go data-plane database. A synthetic same-DB
test does not prove staging or production readiness; any future split-DB
protocol requires an independently safe reviewed handoff. No infrastructure
changes are part of this candidate.

## Before any real Custom purchase or release

Implement and test every existing Go admission route, immutable raw-byte
64-KiB meter, actual fan-out/inbound/replay/mTLS, held acceptance/release/expiry,
funded worker dispatch/polling capacity, paid retention snapshots and readers,
project cap/expansion, source renewal/revocation/account erasure, exact
restricted role wrappers and global readiness/capacity witness. Ensure mutual
fences with the separately reviewed versioned Team/Flex lot authority. No
per-workspace feature toggle, no surprise charges, no invented rates or legacy
term reinterpretation.

This checkpoint intentionally isolates same-database activation before the
complete metering, dispatch and retention implementation. Fresh mandatory
hosted PostgreSQL acceptance runs the actual Go schema plus synthetic
checkout/activation rollback and success fixture. Further runtime work
remains separate and unactivated.
