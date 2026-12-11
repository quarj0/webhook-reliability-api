# Release stress acceptance

Do not merge or deploy this document alone as a release gate approval. Record
the exact candidate SHA and actual environment for each result. A clean unit
test suite is not a production-capacity claim.

## Required gates before promoting the combined release

| Workload | Required evidence |
| --- | --- |
| Django baseline | Existing bounded staging ramp (1, 5, 20, 50 events/sec for 60 sec, 4,560 events), exact acknowledgements and signed receipts; no unknowns or recovered lost acknowledgements |
| Django endurance | Existing 30-minute 0.5 events/sec soak (900 events), strict batch-level gate |
| Idempotency and fan-out | Concurrent duplicate requests, exact durable acceptance/usage, one logical delivery per destination; distinguish retries from duplicate logical work |
| Resource/alert quotas | PostgreSQL last-slot races, mixed concurrent tenants, API/control/support paths and neutral credential rotation; no cap bypass, double reservation, cross-tenant effects or paid overflow without explicit opt-in |
| Billing | Synthetic provider success/failure/pending, lost callbacks, repeated concurrent verification and refunds; exactly-once credits, no unconfirmed pending status or manual retry flow |
| Routing and rendering | Typed predicate and payload fallback boundaries, immutable retry payload, adversarial nesting and output bounds, Go/feature-gate isolation |
| Deployment | Infrastructure cutover stress; real staging old/new API overlap, in-flight reads/writes, worker drain, rollback, Redis/PostgreSQL stability and independent receipts |
| Go candidate | Repeat integrated candidate and separate pool experiment on an isolated dedicated load host; retain existing 7/12/17/200 project workload profiles and failed-peak workload, no lower offered load to manufacture success |
| Frontend | Authenticated cross-stack browser acceptance, expired/revoked session, recovery after transport/gateway failure, mobile and desktop, no write replay |
| CLI | Exact reviewed 1.0.0 wheel/sdist install and help/docs checks; no publication until approved |

All write/load exercises require disposable isolated staging projects or local
synthetic fixtures. Never use customer destinations or real payment credentials.
Do not expand the existing bounded hosted ramp/soak without separate approval,
a dedicated host, an explicit event budget and allowance preflight.

The capacity and soak tools now fail closed when any expected report field is
missing, any accepted/delivered count differs from planned, or any original
HTTP acknowledgement was lost, even if the receipt later confirms delivery.
The latter is a release failure but **not** evidence of lost durable data.
The report separates HTTP acceptance latency from receipt-observed end-to-end
latency and records p50, p95, p99 and p99.9. End-to-end includes polling/drain;
do not interpret it as internal queue latency. These tools do not prove
duplicate suppression; use separate durable reconciliation for that gate.

Do not claim the Go peak, release, or live cutover passed without actual
evidence. Do not merge candidate feature stacks or publish the CLI before
independent review, resolved findings and exact-commit integrated validation.
