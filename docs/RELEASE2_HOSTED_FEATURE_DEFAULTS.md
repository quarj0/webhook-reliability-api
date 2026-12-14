# Release 2 hosted feature defaults

The normal hosted product must not require operator opt-in for published functionality. Plan eligibility, resource caps, permissions, customer preferences and safety controls remain authoritative.

| Legacy setting or condition | Required treatment |
| --- | --- |
| HOOKSTRIDE_ACCOUNT_ERASURE_ENABLED | Mandatory hosted account deletion; provision independent pinned journal, Go cleanup role, retained-finance policy and processing scheduler. Never disable normal account deletion to hide dependency failure. |
| HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED | Enforce published plan policy on both planes; no rollout bypass. |
| HOOKSTRIDE_GO_FLEET_TARGET_ID, explicit pilot project IDs, idle selection | Bootstrap persistent authority, restricted credentials, migrations and fleet reconciliation automatically. No pilot selection in normal hosted deployment. |
| WEBHOOK_INGRESS_ENABLED | Default hosted incoming delivery, after verified encrypted source configuration, egress restrictions and Go provider parity. |
| WEBHOOK_GO_ADVANCED_ROUTE_CONDITIONS_ENABLED | Derive eligibility from the plan; no operator rollout switch after Go parity. |
| HOOKSTRIDE_GO_PAYLOAD_CONTRACTS_ENABLED | Default eligible transformations, consistent across API, publisher and dashboard. |
| HOOKSTRIDE_GO_RECOVERY_ALERTS_ENABLED, HOOKSTRIDE_GO_TERMINAL_ALERTS_ENABLED | Default supported alert infrastructure; customer channel choices, plan caps and alert preferences still apply. |
| HOOKSTRIDE_CONTROL_V1_COMPAT_ENABLED, HOOKSTRIDE_LEGACY_WEBHOOK_API_ENABLED | Retire after v2 client and provider compatibility, drain and historical access verification. |
| WEBHOOK_LOCAL_FORWARDING_ENABLED | Separate unreleased preview; complete security and Go parity before advertising it. |
| Google OAuth, Resend, Paystack, support integrations | Provision real credentials and validate service dependencies; do not fake provider availability. |

The first staging configuration slice fixes account deletion and commercial policy to on in both Django staging Compose variants, and commercial policy to on in both Go staging variants. It is not deployable until the required stores and plan behavior are verified. Settings still validate the erasure dependencies and local/disposable tests may explicitly exercise disabled configurations.

Additional acceptance: active Go grants must be safely sealed and reconciled during workspace/account deletion, rather than forcing ordinary users to contact support merely because a grant exists. Confirm browser binding, session revocation, both-plane erasure, financial retention and restore replay. Preserve the background processing required for erasure, billing and alerts when retiring legacy Django webhook tasks.

Keep emergency billing pauses, rate limiting, isolation, SSRF protections, signing/encryption, MFA, role checks and opt-in customer notifications. Do not expose unimplemented features or remove safeguards.

Before promoting: verify exact hosted build, all three plans, new and existing accounts, account deletion, single owned workspace, provider ingress, fanout, transformations, alerts and billing. The dashboard must distinguish missing dependencies from plan restrictions and temporary outages. GitHub-hosted CI and independent review remain required. No production changes in this slice.
