# Isolated same-database billing QA topology

The existing development backend and Go fleet use separate PostgreSQL databases. The new paid period and legacy escrow transitions intentionally require one actual database transaction; sharing a server hostname or copying a credential is not proof of that requirement. Do not repoint the current DEV or production stack.

This review-only Compose schema proof creates a **fresh, local internal-network PostgreSQL 18.7** with no persistent data, published port, external network or live provider credentials. It builds the actual Django and Go images, applies their normal source and target schema initializers to the same database, and checks both schemas and untouched paid authority. The synthetic owner credential is for schema proof only and must never be used as an API runtime login. No web service, worker, checkout, Paystack request or activation is started. The GitHub-hosted job removes only its own uniquely named disposable stack.

## Later isolated dev-site acceptance

After the actual restricted billing runtime, metering, held/manual replay, inbound/polling, dispatch-rate and retention enforcement, refund/expiry and exact payment policy are reviewed and passing:

1. Provision a distinct owner-approved QA resource with one PostgreSQL database, separately scoped owner/migration and least-privilege Django/Go runtime roles, Redis, test-only synthetic accounts and receiver, private worker network, and a dedicated HTTPS test host. Validate source and target IDs, schema/role grants, pinned runtime manifest and current issuer; no existing DEV or production credentials/data/volumes are copied.
2. Use a scoped isolated provider sandbox (or deterministic local mock first), explicit approved currency/tax/FX terms, and verify the complete quote → consent → payment → paid-pending → committed target/paid clock → actual event debit → retry/hold/replay/refund/expiry path. Never commission paid readiness from a schema proof.
3. Point the existing dev frontend to the QA backend through an explicitly approved isolated preview/test integration, not by modifying the production site's API or silently replacing the shared DEV database. Verify every dashboard billing and event path with synthetic accounts, then remove the isolated test resource when approved.

A split-database deployment remains fail-closed until an independently designed and tested durable cross-database authority handoff preserves the same no-double-debit/no-paid-clock-before-target invariant. No distributed transaction or live topology change is implied by this source.

## Full dormant schema composition fixture

The actual same-database PostgreSQL test installs every reviewed current target authority SQL file in one transaction in a disposable GitHub-hosted database. It verifies the full rollback inventory and absence of any operational pin/paid source/grant. Its schema digest is not a deployment or runtime approval. The separate Compose topology proof remains non-activating; no owner-dev website is wired to it until all provider/routing/session/readiness/payment gates are complete.
