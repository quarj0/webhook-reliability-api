# Paid and multi-project Go readiness

The pilot currently refuses paid subscriptions, active siblings, archived sibling usage/paid subscriptions, existing Django usage and non-finite allowance. The sync loop, managed ingress, history and delivery workers also select a single configured project. Removing the checks alone would copy the workspace entitlement into each project and allow double spending with Django.

## Phase 1: shared Go budget foundation (this change)
A project can be bound to an internal workspace ledger. All current Go acceptance paths write monthly_usage; an AFTER INSERT/UPDATE trigger atomically consumes a finite pre-reserved workspace grant in the same transaction, so competing sibling projects cannot each spend the full shared grant. A missing/expired grant fails closed; exhausted grant rolls back events, receipts and outbox with quota error. Existing single-project behavior remains when no binding is present. No public or sync path creates bindings/grants. Tests use disposable data only. The trigger adds a lookup to the metering hot path; benchmark it before rollout. Any binding and grant creation must happen while intake is fenced, reconcile existing usage, and not permit membership removal while requests can enter. Do not directly insert usage, edit grants or bind real customers to test this change.

## Remaining release blockers
- Authoritative ownership and escrow: Django remains purchase/refund/entitlement authority; reserve finite units under the existing workspace lock, using durable allocation IDs, epoch/version, idempotent cross-database provisioning and reconciliation. Django cannot spend units reserved for Go. Team period boundary/refund and renewal, Flex credit debit/refund, archived usage and old receipts require explicit policy. Expiry is fail-closed for new intake, never blocks delivery of accepted events. No blind balance copy or periodic last-write-wins reconciliation.
- Route ownership: freeze old intake, reconcile actual source counters and receipts, fence stale writers, cut over all eligible workspace projects, preserve identity and history or clearly expose historical engine. Design reversibility without dual charging. New projects use current workspace ownership; no client-side runtime selector.
- Control plane: synchronize all authorized projects with bounded work, versioned configuration and durable ownership; per-project keys, encrypted source/destination config and history authorization. Worker scheduling must support bounded multiple projects without per-project unlimited pools. Keep egress isolation.
- Go grouped atomic candidate must also treat definitive shared quota SQLSTATE HS429 as a rollback-safe individual fallback. Integrate the schema and tests with #376 before promoting; no conflict resolution may discard existing stress gates.
- Paid correctness: Team/Flex/free, multiple projects, concurrent purchases/refunds, renewal, credit exhaustion, retries/replays, mixed engine races, crash between reservation and provisioning, duplicate reconciliation, stale grants, month boundary, tenant isolation. Test actual Django/Go round trip and hosted dev prior to enabling paid traffic. Billing dashboard must reflect shared usage and reserved balances correctly. Do not remove pilot restrictions until these tests pass.

This is the first internal accounting primitive, not paid-plan or existing-customer migration support, and not deployment authorization. All production settings remain unchanged.

## Django escrow and closed-grant reconciliation

The private reservation service uses Django's workspace row lock and reserves from one finite, dated Team prepaid period or one Flex credit balance. Pending reservations reduce the remaining Django balance. Team grants expire at the earlier of the next UTC month and the prepaid boundary. Unresolved grants and consumed allocations that overlap a refunded purchase use the existing manual-review path. A verified plan switch cannot move a Flex wallet with outstanding reserved credits.

The Go database stores the immutable allocation ID, workspace epoch, amount, expiry and allocation-scoped project list. Provisioning retries verify that identity and can bind an inactive managed project with zero existing usage. Intake and the grant counter still commit atomically through the existing usage trigger. Closing the allocation seals that identity under the same PostgreSQL row lock that meters intake. Closing an unapplied allocation creates a tombstone, so a delayed provision cannot reinstate it. Django reconciles a stable per-project counter snapshot once, including usage for projects archived after reservation. Allocation settlement and usage recording share one Django transaction.

For frontend integration, the project usage response's `allowance` object and the owner billing overview's additive `workspace_allowance` object include these fields:

- `workspace_events_accepted` counts Django and reconciled Go acceptance in the UTC calendar month.
- `workspace_go_events_reconciled` counts Go acceptance reconciled in that month.
- `workspace_go_events_reserved` is the sum of unsettled allocations for the month. Some units can already have been used in Go before reconciliation.
- `workspace_go_usage_observed_at` is the ISO 8601 time of the most recent recorded Go counter read for the month. It is `null` when no observation time is available, including older settlements made before this field was introduced.
- Plan and Flex remaining balances exclude escrow holds. The usage serializer's `events_ingested` and the allowance's `events_accepted` include reconciled Go counts. Delivery counters keep their current engine-specific meaning.

The service currently supports one immutable allocation per workspace per UTC month from one entitlement source. It has no external endpoint or scheduled caller. Runtime cutover, reversible ownership and mid-month grant replacement remain prerequisites for paid traffic. Existing single-project pilot restrictions apply.

The PostgreSQL tests use a disposable Django source database and an independently connected Go schema initialized with the data-plane binary. Set `HOOKSTRIDE_ESCROW_TEST_DATABASE_URL` to the local throwaway database named `hookstride_data_plane_test` and run `uv run pytest -q tests/test_go_workspace_escrow.py`. The suite exercises actual Go acceptance SQL, cross-database crash recovery, shared spending under the workspace lock, tenant scope, and reconciled archived-project counters.

## Bounded project sync and delivery workers

For an isolated staging test, use `HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS` to explicitly select up to 200 managed project UUIDs. The staging config sync and worker use the same list. Single-project startup continues using `HOOKSTRIDE_GO_DELIVERY_PROJECT_ID`. Use a JSON mapping in `HOOKSTRIDE_GO_DASHBOARD_READ_TOKENS` for distinct project-scoped read tokens. The existing single pilot token is scoped only to its explicitly configured project. Neither this list nor the worker grows a connection pool per project.

The sync loop keeps each project update in its own transaction, binds the snapshot to a durable target generation, and serializes concurrent refreshes before reading Django. An invalid or ineligible project's transaction does not stop other eligible refreshes. A partially successful refresh reports its failures and keeps the staging sync healthy for the eligible projects. The existing paid, sibling, and prior usage checks still apply.

The delivery worker polls the indexed outbox once per interval for due project IDs, rotates across ready projects, and uses one worker pool, one receiver transport and a single bounded retention loop. The existing claim and destination checks remain authoritative. The allowlist controls delivery scheduling only. Moving intake and history between runtimes still requires durable ownership fencing and rollback.

## Sealing allocations after a refund

A provider-confirmed refund of a settled purchase records a seal request for each unsettled workspace allocation whose expiry overlaps the purchase. The request is durable with the refund record. A request blocks provisioning retries for that allocation. A processed refund that requires entitlement review also blocks new reservations from the affected subscription and plan.

For an authorized pilot, point `HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL` at the authoritative Go database and run `python manage.py seal_refunded_go_allocation --workspace WORKSPACE_UUID --allocation ALLOCATION_UUID`. Initialize the Go schema before using the command. An allocation records the target database identity before Go publishes the grant. A different target cannot settle that grant. An older allocation without a recorded target identity adopts the trusted target on its first operation after upgrade.

The command can be retried after Go commits the fence or Django becomes unavailable. It reconciles the final settled intake count and reports a counter mismatch while keeping the Go grant sealed and the Django credits held. Accepted jobs can still deliver. A published Go grant can continue accepting until the fence commits. Unused units from a sealed grant stay held while an overlapping confirmed refund needs entitlement review. The hold prevents unresolved units from returning to the Django spendable balance. The command is operator-invoked and does not activate paid ingress.

## Open allocation usage

Use `python manage.py reconcile_go_allocation_usage --workspace WORKSPACE_UUID --allocation ALLOCATION_UUID` with `HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL` set to the provisioned Go database. The transaction reads the committed grant and its project counters from one PostgreSQL snapshot. Reconciliation publishes cumulative counts to Django, including archived project usage. A delayed older snapshot cannot overwrite a newer observation. The full Flex reservation stays unavailable until final settlement. Both observed Team spend and unused reserved units count against the prepaid period. The command performs no Go writes and has no automatic schedule.

The control-plane project usage `allowance` and billing overview `workspace_allowance` report observed Go acceptance in `workspace_go_events_reconciled` and `workspace_events_accepted`. The latter includes Django acceptance for the same month. Project `events_ingested` also includes observed Go acceptance. Use `workspace_go_usage_observed_at` to show the freshness of the recorded Go counters. Reserved units include any observed acceptance still held in an unsettled allocation.

## Account erasure and escrow

Account deletion requires pending Go allocations to settle before the workspace is frozen, using the same authoritative Go fence and Django reconciliation used for normal closure. Refund-driven closures can use the refund seal command. Offline restore also requires any restored open source allocation to be reconciled before erasing its Go records.

The Go erasure transaction verifies any recorded database authority, checks workspace and project scope against the existing bindings and grants and requires the workspace grants to be sealed. It then removes those grants and bindings before deleting the captured projects. Any scope or settlement mismatch holds the erasure for review. Existing payment and refund retention continues alongside this check.
