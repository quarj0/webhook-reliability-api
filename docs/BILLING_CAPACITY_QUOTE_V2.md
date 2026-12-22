# Non-payable Control v2 capacity planning

The prospective billing architecture must not change the currently payable
catalog, purchases, balances, entitlements or checkout. This draft delivers
capacity planning and a read-only contract-entitlement projection, separately
from the current prepaid payment-intent hardening and #893 candidate pricing
arithmetic. Nothing here can charge a payer, reserve metered usage or grant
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
  canonical capacity revision, per-tier fits/constraint failures, the first
  standard fit in Free → Flex → Team policy order, and whether separate
  commercial review is required. A fit is not a purchase recommendation or
  a guarantee of capacity/runtime. An Enterprise feature is never substituted
  for an ordinary-plan cap. This deliberately does not quote throughput,
  regions, custom quotas, a monthly-price number, currency, tax or FX.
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

## Review gates deliberately not invented

A payable product needs independently approved catalog/version effective
dates, finalized prices/currencies/FX/tax, consumption accounting and
spending-cap locks, negotiated Enterprise capacity/SLA and versioned
resource entitlements actually enforced by both Django and Go. Upgrades and
downgrades need approved proration, effective dates, contractual retention,
existing-purchase continuity and non-destructive over-cap behavior. Automatic
top-up and metered charges require explicit renewable consent, supported
provider authorization, revocation, hard caps, historical settlement and
explicit failure handling; no API here claims or executes them.

Test and approve real provider sandbox and production capacity separately.
Do not publish tentative #893 costs or treat this proof as payment authority.
