# Dormant restricted dashboard-read candidate

No deployment, bootstrap, role grant, HTTP route, publisher, charge or readiness
selection uses this file. The existing legacy and timing v2 inventories remain
authoritative, and granting only some new functions is intentionally rejected by
the current readiness checker. A later protected, independently reviewed exact
complete activation inventory and candidate source are required before routing.

New read-only functions use the exact restricted API session identity, a single
dashboard digest, exact Production project, finite current config lease and
bounded pagination/window. Never query direct tables using the runtime login.
DLQ counts only unresolved failed HTTP lineages, preserving historic failures.
Analytics retains the exact DEV histogram/coverage core, bounded capacity and
real nullable timings; it additionally requires a current finite actual Team
source entitlement and commissioned exact same-workspace target grant, not
merely a dashboard digest. The paid generation, grant, target and handoff
receipt is internal only and rechecked after the query. Basic metrics and DLQ
remain independently available under their own scope. Custom and any paid
runtime not yet commissioned remain unavailable; no guessed plan or flag.

The isolated PostgreSQL fixture tests exact old readiness before grants, then
test-only scoped execute authority for these functions and verifies actual Go
adapter behavior, same-project/destination lineage, unrelated/customer/duplicate
digest denial, direct table denial, historical counts, real histogram bins and
late credential revocation. This is not live commissioning proof. Production
workspace allowance and security observation/worker readiness need their own
exact restricted authority integration before this complete read cohort activates.
