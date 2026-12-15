# Release 3 — default-on acceptance and request accounting fixtures

Design-only extension of tasks 00–01. R2 acceptance remains a prerequisite to task 02. No runtime implementation, CI changes or deployment.

## Default-on acceptance matrix

Source snapshot: backend-dev `1cf4ed3647a6f25d298e037a6a0e370d93a2ff4e`, apps/billing/plan_policy.py. Existing approved feature mapping, not a new pricing decision.

| Capability | Free | Flex | Team |
|---|---|---|---|
| Baseline reliability, signed ingress and outgoing delivery, ordinary retries, safety backpressure | Available | Available | Available |
| Advanced routing, payload transformations, Slack alerts, prepaid notification-credit eligibility, bulk replay | Restricted | Available | Available |
| Custom webhook alerts, advanced recovery, advanced analytics | Restricted | Restricted | Available |
| New R3 configurable rates, concurrency and custom retry overrides | Use approved policy when finalized | Use approved policy when finalized | Use approved policy when finalized |
| Active project cap | 1 | 3 | 10 |

For each accepted release capability, exercise a fresh deployment with no legacy rollout environment variables, a newly registered workspace, a newly created project, upgrade and downgrade, and revoked membership. Use the same contract across API, dashboard, Go configuration publication, actual execution and supported SDK/CLI routes. Assert feature availability follows plan, not legacy flags; missing credentials or a paused destination must not bypass security, and automatic charges still require consent. Retain accepted retry snapshots on downgrade while clamping new admissions. No operator activation or project-specific allowlist. Temporary staging compatibility checks are not product gates. Fail release acceptance for a hidden or disabled included feature. Existing plan restrictions are not changed by this fixture; no new premium price or limit is inferred.

## Request ledger dry run

Run `node docs/release3/request_ledger_dry_run.mjs`. The synthetic request ledger separates offered, unsent, issued, acknowledged new, duplicates, definitive rejections and uncertain responses. A keyed uncertain response is resolved before totals are accepted. Includes keyless acknowledged intake, a zero-route incoming operation, replay lineage and independent monthly period and grant deltas. Detects mutations including same-total shifts between periods or grants. This oracle is deliberately synthetic: no actual receipts are queried and no production metering is verified. Real integration must read durable receipts, child states, actual usage and grant deltas independently, verify fingerprints, handle partial bulk and ambiguous keyless requests explicitly, and add refund and retention coverage before acceptance.

## Handover readiness

As checked on 2026-12-15, #447 and #841 are open; #859 remains open, #864 merged. Do not treat #856 merge as production acceptance. Task 02 requires the exact accepted production revision, image digests, migration leaves, role grants, schema checksum, entitlement matrix, runtime mode evidence and same-revision CI. Preserve R2 branches and deployment. No full R3 CI until handover.
