# Dormant Testing callback history and 48-hour retention

Receipts in the isolated Testing store are visible for **48 elapsed hours**
from accepted receipt time in PostgreSQL. At exactly 48 hours they are
excluded from the history read even if a physical sweep has not yet run.
Neither reading history nor switching dashboard modes resets receipt age,
deletes a project, or modifies quota. A future dashboard reader should
use the persisted receipt ID and the `(received_at, receipt_id)` cursor;
it must never return Testing data for a Production project. These receipts
are simulated callback metadata only and do not prove real delivery.

The SQL in `dataplane/testing_retention.sql` is not imported by production Go
schema initialization or assigned to a role. A reader uses the exact canonical
Testing workspace and project after the serving tier verifies active membership.
A separately qualified maintenance principal can sweep at most 250 expired
rows per call for a single explicit Testing workspace/project. This includes
inactive projects because deactivation must not defeat expiry. An in-flight
receipt writer holds the source lock, so a sweep skips that source and retries
later. Deletion does not refund Testing units, touch Production budgets, or
mutate project/source configuration. A dashboard view never accesses receiver
URLs, payloads, verification digests or credentials through this contract.

No new scheduler or maximum physical deletion lag is implied. Before release,
prove bounded sweep lag under load and lock contention with the actual
least-privilege role, including customer erasure and rollback. While a receipt
exists it is the callback deduplication record; physical deletion removes that
evidence. Do not schedule pruning against real callbacks until the verifier
rejects stale authenticated events or a separately approved minimal dedup
marker can preserve the required retry horizon without prolonging visible
Testing history. A retry must never be billed again merely because its original
receipt aged out. Quota consumption and control-plane configuration are not
history and are not removed by these statements.

This is not the dashboard's database-backed Testing product. Remaining work:
server-side Testing project/resource CRUD and membership checks, explicit mode
routing with no local-state or Production fallback, independently bounded
admission and isolation, no-network simulation and attempt persistence,
API reads/reloads, tenant-safe stream updates, and staged integration/acceptance
with the actual provider bridge and isolated role. The existing Production-only
project/storage fences and uncommissioned Testing publisher remain unchanged.
