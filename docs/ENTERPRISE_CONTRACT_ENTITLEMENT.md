# Canonical Enterprise commercial entitlement

An independently approved, real Enterprise commercial agreement is recorded in
`billing.WorkspaceEnterpriseContract`, not in each feature's setup state. All
approved, currently valid Enterprise workspaces receive the same canonical
feature package in `billing.plan_policy.ENTERPRISE_CONTRACT_FEATURES`:
`saml_sso` and `mtls`. The latter requires its own runtime integration and
credential setup; a billing record cannot itself create credentials or bypass
deployment readiness.

The canonical helpers in `apps.billing.enterprise_contracts` resolve the
current exact workspace and time validity. Scope, ownership, roles and MFA
remain separate authorization checks. Old workspace- or project-specific
pilot records are not evidence of a real commercial agreement and are never
silently backfilled. A replaced agreement has a distinct identity; revoked or
expired commercial trust does not resurrect old scoped credentials.

The existing Free/Flex/Team event allocations, prepaid purchases, quotas and
resource limits are **not** reinterpreted as Enterprise quotas. Negotiated
Enterprise event/project capacity, contract-defined prices and settlement
still need their own reviewed billing integration. Do not invent capacity or
price defaults or offer a public Enterprise checkout without actual agreed
commercial terms.

Only an independently authorized billing operator can record an approved
agreement using `record_enterprise_contract` on the verified deployment. The
opaque commercial reference must be globally unique, the real validity window
explicit, and a current agreement replacement explicit. Revocation requires
the exact workspace and current commercial reference. No customer API can
self-grant or extend a commercial agreement. Record only agreements already
approved through the organization's commercial process; the command is not a
plan purchase, pricing calculator or approval authority. Audit events record
exact internal agreement ID and validity, not sensitive agreement artifacts.

Disposable development acceptance requires separate authorization for a
synthetic fixture agreement. Never create or activate such fixtures on
production or an existing customer workspace.
