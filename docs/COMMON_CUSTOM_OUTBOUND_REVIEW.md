# Common verified Custom and EventPlan outbound acceptance — review only

Composition preserves the exact reviewed #1337 restricted outbound adapter
and #1336 paid Custom meter/source witness. The shared full xid8 creation
witness blob is identical. The only shared acceptance change is automatic
exclusive authority choice under the same exact scoped credential/workspace
lock and global target/runtime manifest pin. An unsealed Custom period
excludes EventPlan even if stale, and two or no versioned authorities refuse
rather than fall back to calendar grants. The existing EventPlan branch
keeps its receipt, allocation and debit semantics. Custom acceptance calls
the owner-only same-transaction funded receipt/debit primitive after exact
event/outbox/receipt creation, with verified original raw UTF-8 bytes.
Historical exact duplicates return the original receipt before new debit.
No client-generated receipt key is required for ordinary single submission.

The actual isolated TLS test runs both existing mixed-lot EventPlan cases
and a real paid Custom source/target fixture via the same restricted Go
adapter. Custom source stop rejects new paid admissions but retains exact
historical duplicate receipts. A global manifest mismatch refuses. No
direct ledger privileges, no normal schema loader, no production/DEV
runtime role grant or payment activation. The standard API constructor
is intentionally unchanged pending exact readiness for all routes.

Custom funded HTTP dispatch/retention is a separate reviewed sibling.
Manual replay, native inbound charging once per distinct notification,
polling, negotiated credit holds and source/target rollover/reconciliation
must be integrated before actual checkout opens. Existing split DEV
source/target remains unchanged; test later in separately authorized
isolated same-DB QA rather than unverified distributed clock transition.
