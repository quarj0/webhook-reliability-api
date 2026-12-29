# Dormant dashboard schema prerequisites (review only)

The first compatibility cohort and reviewed auth/CLI schema are prerequisites.
This candidate introduces 48 new migration nodes, preserving existing source
identities. 26 dashboard nodes are exact-pinned: 21 unchanged DEV nodes and five
new reconciliation/default-only nodes. The latter preserve old writer defaults
when local forwarding or support transcripts omit new columns. All run in the
existing durable transactional expansion; no reverse migration is proposed.

No new route, credential authority, Ops reader, charge, product pricing, renewal,
credit meter/hold activation, or runtime rollout is authorized by these files.
The dormant portal domain billing table requires its existing predecessor
notification tables, not activation of credit hold. New application role rights
are not granted. Only the already reviewed SELECT-only isolated backup identity
may read new tables/identity sequences under its exact existing role policy;
the three Studio/secret challenge tables retain no-policy RLS.

Hosted histories must prove the same exact main and DEV migration prefixes,
fresh SQLite graph, old SQL/ORM writers, owner/backup/nonowner ACLs and exact
post-catalog inspection. The independent same-database Go rehearsal must prove
unchanged restricted runtime schema catalog and role privileges before and after
the Django migration. Unknown migration identities/defaults/RLS/ACL are refused.

Before any actual production expansion, the exact current serving revision,
immutable candidate, ordered manifest, live owner/backup ACL and PostgreSQL/Go
catalog evidence must be separately reviewed and owner-approved. Native check
success alone does not authorize a live DDL action. Existing protected timer
remains fail-closed until that manifest and needed exact controller compatibility
are installed. Dormant schemas are not proof of actual feature readiness.
