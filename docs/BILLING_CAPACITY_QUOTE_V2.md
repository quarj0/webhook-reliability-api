# Non-payable Control v2 capacity planning

The prospective billing architecture must not change the currently payable
catalog, purchases, balances, entitlements or checkout. This draft delivers
capacity planning and a read-only contract-entitlement projection, separately
from the current prepaid payment-intent hardening. The non-payable monetary
preview reuses the exact #893 candidate pricing arithmetic. Nothing here can charge a payer, reserve metered usage or grant
a plan feature.

## Project-owner contract

The exact active Production project and active workspace owner are required
for every read and write. Normal Control token/MFA rules and workspace-scoped
SAML rules apply; project API keys, viewers, other projects and Testing scopes
cannot access these endpoints. Responses are private/no-store.

- `POST /control/v2/projects/{project_id}/billing/capacity-quotes/`: request
  positive whole-number `resources` and/or canonical `enterprise_features`
  (`mtls`, `saml_sso`). Supported resource keys: `workspace_projects`,
  `project_api_keys`, `project_destinations`, `project_sources`,
  `project_routes`, `project_reference_bindings`, `project_registration_keys`,
  `retention_days`. Resources are capacities, not reserved slots. Unknown
  options or duplicate Enterprise features are rejected.
- The preview returns a schema version, existing product-policy version,
  canonical capacity revision, per-tier resource and proposed security feature fits/constraint failures, the first
  standard fit in Free → Flex → Team policy order, and whether separate
  commercial review is required. A fit is not a purchase recommendation or
  a guarantee of capacity/runtime. The legacy `enterprise_features` input now
  requests security features from the approved draft-6 packaging: mTLS fits
  Flex/Team; SAML SSO fits Team. `lowest_standard_resource_fit` ignores feature
  requirements; `standard_fit` requires both resource and feature fit. The
  catalog revision binds the proposed feature matrix. No preview grants access. This existing resource-fit route deliberately does not quote throughput,
  regions, custom quotas, a monthly-price number, currency, tax or FX.
  The separate monetary preview below is advisory, not a resource-fit decision.
- `POST /control/v2/projects/{project_id}/billing/capacity-quotes/verify/`
  accepts the stateless `quote` returned by planning. It uses a dedicated
  signing purpose, exact workspace/project/owner, and a 15-minute deadline.
  Unknown or unrelated proofs give 404, expired ones 410, and a changed
  capacity revision or unsupported quote version returns 409. Plans are
  re-evaluated against the same current canonical inputs; no billing record
  is created. This signed capability cannot be used to check out or grant
  an entitlement.
- `GET /control/v2/projects/{project_id}/billing/commercial-entitlements/`
  reads the effective resource plan and actual workspace project slots under
  the existing model. It shows only the canonical feature package and deadline
  of an exact approved, current Enterprise agreement. A revoked, expired,
  superseded or missing agreement does not confer the package. No opaque
  commercial reference, entitlement overrides or runtime readiness are exposed.
  Future custom resource allocations cannot be inferred from the feature package.
  `proposed_security_features` is a separate advisory list for the current
  standard resource plan, not authoritative credential eligibility.
  `security_entitlements` resolves actual, uninterrupted paid subscription
  authority for mTLS or SAML and the independently approved Custom agreement.
  It reports inclusion, active standard plan with deadline (null if undated),
  and Custom contract eligibility, never identifiers or deployment readiness.
  It does not issue credentials, activate runtime, or promise SLA terms.
  This read depends on the paid security authority foundation and both feature
  implementations must be independently accepted before any production rollout.

## Prospective pricing preview, not payment

- `POST /control/v2/projects/{project_id}/billing/pricing-preview/` takes the
  selected `plan` (free, flex, team, custom), and `event_units` as prospective
  credit units. Optional Custom-only `workspace_projects`, `retention_days`
  and `delivery_capacity_per_second` are exact positive integers, not strings,
  booleans or decimals. No client-provided price, currency, catalog override
  or feature grant is accepted. Custom retention accepts 7–90 whole days at
  the included price (default 90), then 120–360 days in 30-day increments.
  Selections below 7, between add-on increments, or above 360 cannot produce
  a quote. The catalog revision changes so stale advisory quotes fail closed.
- The response contains canonical catalog/product-policy revision, credit
  unit policy ID (`payload-64kib-v1`), selected and included-adjusted capacity,
  integer USD cents, billing period, exact rounded additive line items and
  an independently signed 15-minute token. Both
  `commercial_review_required=true` and `payment_available=false` are
  unconditional. Above the bounded advisory quote envelope returns 422
  `COMMERCIAL_REVIEW_REQUIRED` without an amount or proof. The ordinary
  capacity quote and pricing preview cannot exchange proof tokens.
- `POST /control/v2/projects/{project_id}/billing/pricing-preview/verify/`
  repeats authorization and checks scope, expiry, schema and candidate
  revision before recomputing. Unknown/tampered/cross-project proofs are 404;
  stale schema/policy are 409; expired proofs are 410. Verification creates
  no reservation, contract, entitlement, payment or charge.
- A quote request for 3M prospectively billable credit units, 15 projects,
  120 retention days and 100/s shared workspace delivery capacity returns
  21,250 cents, compared to 10,000 cents for base Custom. No infrastructure
  capacity or commercial binding offer is implied. Public price preview
  uses the same checked fixture and is distinct from actual live catalog.
- Existing purchases keep `event-v1` accounting; prospective quotes use
  one unit for each started 64 KiB of accepted uncompressed payload from
  zero through the unchanged 256 KiB maximum. No charging change is
  performed by these routes and compressed bytes don't affect credit units.
  Changes in the catalog or quote algorithm require version/revision updates
  before any payable release.

## Review gates deliberately not invented

A payable product needs independently approved catalog/version effective
dates, finalized prices/currencies/FX/tax, consumption accounting and
spending-cap locks, negotiated Enterprise capacity and any future separately approved SLA and versioned
resource entitlements actually enforced by both Django and Go. Upgrades and
downgrades need approved proration, effective dates, contractual retention,
existing-purchase continuity and non-destructive over-cap behavior. Automatic
top-up and metered charges require explicit renewable consent, supported
provider authorization, revocation, hard caps, historical settlement and
explicit failure handling; no API here claims or executes them.

Test and approve real provider sandbox and production capacity separately.
Do not publish tentative #893 costs as binding/available offers or treat this proof as payment authority.

The draft-6 pricing catalog also describes logo entitlement for all paid plans, one included customer-owned portal hostname for Team/Custom, and a proposed Flex hosting add-on. These are not active hostname permits, and neither domain registration nor any add-on price or payment authority is quoted here.
