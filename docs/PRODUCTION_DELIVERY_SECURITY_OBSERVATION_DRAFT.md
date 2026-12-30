# Dormant restricted production delivery-security observation

This is a review-only SQL authority contract. It does not install schema,
change grants, expose a Go route, change the serving worker, or alter the
current 13-function production API readiness inventory. The required policy
remains mandatory whether or not an observation is available.

A dedicated worker implementation must first pass the actual network isolation
preflight and attempt an ordinary HTTP request through its fixed mandatory
filtering proxy. While holding the exact outbox lease in its ordinary result
transaction, it may request version 1 and set the transaction-local
`hookstride.security_dispatch_lease` to that exact lease ID. The SQL derives
and clears all scope/authority/time fields; a previous worker omits the
version and continues to write ordinary attempts. This trusted-worker
observation is not a cryptographic or fleet-wide audit, nor a receiver-delivery
success claim. mTLS, polling, skipped/deferred/preparation-only attempts
must not be represented as ordinary network observations.

The receipt binds a current active Production project's worker/publisher
roles, exact authority and handoff epochs, exact workspace allocation and
grant epoch, exact grant membership, matching event/outbox scope including
destination, next attempt and nonexpired lease. The trigger acquires exact outbox and
project locks first, then only a prospective sampled observation locks the
workspace mapping, grant and grant-project row. Wall-clock lease, config
and grant deadlines are checked again after waiting. It does not persist the
lease, credential, address, payload or header. Reader requires a unique
current dashboard digest across key families and exact project/handoff,
current live authority and same allocation/grant; only an observation within
15 minutes returns its timestamp. Old or invalid authority is unavailable,
not an assertion of observed security.

None of the new functions is executable by the currently restricted API
or worker login. The native CI step exercises the source against an actual
disposable PostgreSQL bootstrap, uses PostgreSQL session authorization to
verify role-specific checks and ACL behavior, briefly grants only the exact
reader within the rollback-only test transaction, and verifies old readiness
after rollback. Direct table and authority-helper reads are denied. In a
separate disposable clone, native PG actual worker/API TCP logins prove a
real blocking project-row lock expires the lease before release, preventing
an observation; a distinct current lease succeeds and the API cannot read
the raw receipt table. This is not evidence of actual running worker or
network isolation: a separate actual Go worker/proxy/HTTP acceptance
regression, exact restricted API
adapter and reviewed complete role/readiness inventory are required before
installing. Do not grant this routine alongside an unchanged legacy readiness
check: its additional authority must make that old inventory fail closed.
Timing/history and security observations must compose one exact complete
new inventory, not arbitrary optional subsets. No broad table grants, direct
fallback or production execution should follow from this draft alone.
