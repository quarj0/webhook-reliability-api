# Production promotion migration reconciliation (review only)

This draft is rooted in backend-dev `b389773467102f862f0751ec0762a34f26afe781` and carries the exact migration-reconciliation files from main `5254ba9caf77cae33cac60a3f3c106ebba0ee769`. It is not a production release candidate, a schema executor, a combined branch merge, a Go ownership transfer, or a deployment authorization.

## Concrete migration defect

Current main includes both the historical production alert counter and typed-route histories. backend-dev's corresponding historical migration files use direct AddField/constraint changes; the main versions already use guarded idempotent shared-column and typed-route operations. Preserve main's exact files and migration identities rather than fake-applied rows, delete files, renumber old migrations or replay DDL. The new ingress migration joins the main `0011_merge_native_setup_and_production_routes` and backend-dev `0017_testing_metadata_recovery` leaves without data operations.

The review-only hosted PostgreSQL 18.7 matrix applies each pinned history independently to an empty disposable database under a non-superuser role, seeds two separate workspaces, legacy-safe typed and plain routes, alert counters, encrypted signing material and retained events, then performs forward migration twice. It checks complete migration ancestry, model state, exact route uniqueness and legacy-safe constraint enforcement, and preservation of all fixture rows and signing credentials. This is synthetic migration compatibility evidence, not a rehearsal on the actual serving database, and does not prove the full cross-runtime code composition.

## The branch divergence is not a routine merge

The complete git-tree comparison, including all paths (not the compare API's capped file list), at these exact branch heads found:

| Development branch | Unique changed paths on dev | Unique changed paths on main | Paths changed differently on both |
|---|---:|---:|---:|
| backend-dev | 496 | 125 | 41 |
| frontend-dev (`fac1ee850e32a0899b673ac6e05d031a2ccb42f8`) | 356 | 981 | 178 |

The backend overlap includes 23 Go paths (including schema, budget, admission and inbound authority), six Django app paths (notably Go commission, inbound sync, escrow and support), settings, CI, lockfile, tests and SDK fixtures. Direct branch promotion is unsafe; do not overwrite main-specific operator infrastructure, security fixes, production migration histories or restored dashboard UI. The frontend promotion remains separate from the public-only reviewed candidate.

## Remaining ordered release gates

1. Review this narrow schema-history reconciliation together with existing actual-old-to-candidate migration compatibility PR #1112 (51 original migrations plus four forward defaults). If #1112 is composed or main advances, re-evaluate all migration leaves, retain every exact historical identity and rerun the complete upgrade rehearsal. Do not copy the new defaults blindly; their four new migration leaves also need explicit graph reconciliation. Existing main already contains the reviewed OCI bridge recipe (#1126); #1195 publication/evidence tooling remains review-only. Verify exact approvals and immutable private registry evidence separately; no publication here.
2. No whole-branch promotion until relevant backend security fixes and each required API/upgrade dependency has passed actual review. Establish one scoped main-based candidate preserving the 125 main-side paths and explicit reconciliation of 41 overlap paths; validate cross-runtime contracts with exact role/scope/DB/Go admission and rollback tests, not old branch-only green checks. Keep new commercial offers and other unreviewed upgrades nonpayable and dormant.
3. Require fresh exact candidate CI, the three independent exact-revision runtime image receipts, bridge image and authorization pins. Before any authorized migration, rehearse the exact combined candidate and immutable legacy bridge against a disposable copy of the independently verified encrypted production backup, verify old-insert compatibility, HMAC, v1 and queue/usage conservation, and measure lock time. Never restore over production writes or downgrade schema automatically.
4. Actual first-dual route/DB journal, legacy inbound history ownership, Go bootstrap with dedicated role/TLS pins, least-privilege transport, configuration publication, scoped ingress/worker authority and live signed delivery remain operational commissioning gates. Readiness/production traffic must not be inferred from synthetic tests. Only after explicit review and operator approval can an authorized deployment and two normal repeat releases prove the permanent controller. No change to actual production, public routing, credentials or installed dashboard is authorized by this review.
