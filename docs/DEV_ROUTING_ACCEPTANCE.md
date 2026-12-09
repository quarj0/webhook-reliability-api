# Development routing acceptance

Django owns configuration and authorization. Go owns inbound routing and outbound delivery. Do not enable legacy Django event processing to pass Go acceptance. This runbook is for development only; do not change production flags, projects, or deployments.

## What can be tested

| Capability | Release evidence | Hosted dev gate |
| --- | --- | --- |
| Typed advanced conditions for Go-managed Custom sources | Evaluator and encrypted control-plane snapshot synchronization merged in #497 | Verify the deployed Go revision includes #497, synchronize the test project, and check the source advertises `advanced_conditions: true`. |
| Typed advanced conditions for Go-managed Shopify | Backend and dashboard support merged in #498 and #499 | Use the same isolated Go pilot as Custom; edit the existing default rule to test filtering, and use fields from the signed JSON body, not unsigned topic headers. |
| Go payload transformation and delivery preview | Go runtime and private preview merged in #500 | Require the same Go delivery-format contract in preview and real delivery. A legacy Django preview or the Go top-level allowlist/rename format does not pass. |

## Paid workspaces and the Go pilot are separate lanes

When commercial entitlements are up, Flex and Team can use advanced routing;
Free cannot. The current Go commissioning path refuses paid subscriptions,
active sibling projects, and previous Django intake usage, so enabling the
Go switch cannot make a paid Team workspace a managed Go project. Do not
disable commercial enforcement on a shared paid dev deployment or exempt
a real workspace from Go intake guards merely to make the editor appear.

A controlled Go routing rehearsal needs its own isolated, unused single-
project Free test workspace, with no paid plan, and its own development
deployment without commercial plan enforcement. This proves engine behavior
only. Paid Go activation stays blocked until the
[workspace billing and ownership cutover](GO_WORKSPACE_BILLING_MIGRATION.md)
is reviewed and verified; keep the two acceptance results separate.

## 1. Verify the dev deployment

- Record the exact deployed Django, Go, and frontend revisions. Check migrations, API readiness, and worker health. A merged PR alone is not evidence of deployment or activation.
- Use a disposable dev project configured for Go-managed Custom ingress and a test receiver you control. Confirm dev ingress, encrypted configuration synchronization, and egress protections are working, and that only Go processes that project's events.
- After verifying the deployed Go revision and synchronized configuration, enable `WEBHOOK_GO_ADVANCED_ROUTE_CONDITIONS_ENABLED=1` in the isolated dev Django API and Go `config-sync` services. Inspect the effective configuration: existing environment overrides take precedence. Do not enable the unrelated legacy Django flag to make the controls appear.

## 2. Test Custom routing through the dev site

1. Open the dev dashboard's Incoming view. Confirm the selected Custom source exposes rule controls and the source list from `GET /control/v1/projects/{project_id}/incoming/sources/` returns `advanced_conditions: true` for that source. Missing or false means blocked, not passed.
2. Save `all` and `any` conditions. Reload the page and verify the persisted rules match what you saved. Submit signed synthetic events that match and do not match; confirm that only intended destinations receive them, without duplicates. Verify unsupported sources do not expose advanced controls.
3. Verify `eq` on numbers, booleans, strings, and explicit null; verify `exists` distinguishes a present null from an absent field. Confirm validation rejects invalid structures, legacy selectors mixed with typed conditions, disallowed paths, and over-limit conditions.
4. Confirm fan-out, signature verification, retries, replay, and project authorization on the Go delivery path. Use only test destinations and synthetic events.

## 3. Test payload transformation and preview once Go support ships

1. Confirm `GET /control/v1/projects/{project_id}/delivery-preview/` returns `available: true` for the same Go-backed test project. If unavailable, record the gate as blocked.
2. Through the dashboard, preview the envelope, raw JSON, and mapped JSON formats. For each format, compare the rendered body to an actual signed Go delivery of the same sample, accounting for sample metadata. Verify the signature against the transmitted bytes.
3. Confirm preview does not save settings, create events or deliveries, debit quota, or contact the test destination. Confirm project authorization and supported validation errors.

Record each step as pass, fail, or blocked, with the deployed revisions and observed browser or delivery evidence. Keep routing and payload-format results separate; a passing routing smoke test does not unblock payload preview or production.

## Verify Free, Flex, and Team access

Use the approved policy version through `HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=1`
in the reviewed Django staging stack. Configure the same setting on the Go
configuration sync when testing an eligible Go project. The existing routing,
ingress, payload-contract and notification rollout switches still apply. Saved
Ops drafts do not activate a new policy.

Use separate synthetic Free, Flex, and Team workspaces. Confirm their effective
plan and included features on Billing, including in a sibling project of a paid
workspace. Check the configured resource ceilings, invitations, typed routing,
raw and mapped JSON, external alert eligibility and 30-day analytics. Keep the
short analytics windows and normal signed envelope available on every plan.
Expire the synthetic Team pass and check that Free restrictions apply. Existing
destination formats stay readable and can be returned to the standard envelope.
Check that a downgrade never converts a typed route into an unconditional rule.

Use Django delivery for paid tier acceptance until the
[paid Go billing gates](GO_WORKSPACE_BILLING_MIGRATION.md) pass. Verify
Go dead-letter gateway and bulk replay separately with the
[Go recovery contract](GO_DEAD_LETTER_RECOVERY.md).
