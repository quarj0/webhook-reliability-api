# Dormant paid-security authentication prerequisite — review only

Stacked on #1333 exact 5e45a1ba, with no production migration or feature
activation. Source authority from staged DEV e2746021, preserving the exact
immutable paid security epoch and Team SAML migration bodies. The existing
main legacy model, plan limits, checkout and token issuance remain unchanged.

## Exact schema graph

- Preserve controlplane 0017_join_legacy_defaults_and_login_histories from
  the dormant identity candidate and exact DEV
  0017_projectsubscription_security_entitlement_epoch. New empty
  0020_join_dormant_auth_paid_security joins them. Leave the existing DEV
  CLI 0018_clidevicegrant and 0019_cli_device_revocation_fence names available;
  CLI promotion must separately preserve those identities and join its later
  leaf to this one. Its new purpose field needs proven old-writer default
  compatibility, not changing the historical migration.
- Preserve security 0007_saml_membership_revocation_search_path from #1333 and
  exact DEV 0007_workspacesamlconfiguration_paid_team_authority. New empty
  0008_join_paid_saml_and_revocation_histories joins both and the controlplane
  paid-security leaf.
- Paid security epochs are DB-maintained generations, not purchase grants or
  dynamic billing. Scope reads use the exact approved active Team/Flex row
  and, where appropriate, an existing approved Custom contract. SAML permits
  Team or approved Custom; mTLS permits Flex, Team or approved Custom.
  The read-only helper source is from DEV byte-identical; no live route mounts,
  SAML token issuance, plan activation, payment call, entitlement seeding or
  provider action. Existing resource/credit limits are not modified.

The isolated PostgreSQL fixture extends #1333's main and earlier DEV histories
through the actual DEV paid epoch / Team SAML migrations. It tests preservation
of a pre-existing DEV epoch, main old-writer subscription backfill, old ORM
insert triggering generation, exact scoped read and unrelated workspace denial,
partial binding refusal and cancellation/reactivation not reviving the bound
authority. Existing old token writes, ordinary whrctl acceptance, mislabeled
SAML denial, opaque identity irreversible and restricted revocation search-path
checks remain. The legacy runtime must not reverse historical identity or paid
generations after any actual trust binding, and the forward DDL / writer and
controller proof is separate from this isolated source review.

## Next exact runtime dependency, before real availability

1. Settle current main production forward rollout; #1333 and this stack
   remain review-only until separately approved exact append-only schema manifest
   and old writer proof. No account/project/billing record reset.
2. Compose SAML assertions, pinned IdP settings, login/domain/binding, exact
   token family and default-deny scope from current DEV. Keep original bearer
   locks, role/MFA, commercial epoch, recency/revocation and tenant+resource
   authority. Test actual XMLSec/SAML/PG, no anonymous or unrelated route use.
   Existing ordinary control and (when independently composed) CLI purpose
   tokens must not acquire SAML scope or escape their own confinement.
3. Testing remains separate from Production: current main schema explicitly
   requires Production on the old Project table while its separate dormant
   Testing models never create production delivery/checkout or network
   authority. Compose exact DEV testing_workspace_api/resources/events/recovery,
   simulation/commissioning/retention and source inventory with current
   reviewed plan_policy, workspace_entitlements and native setup/verification/
   payload/routing helpers; exact scoped SAML lock and ordinary user role
   before resource read/write; separate per-plan allowances and safety bounds.
   Preserve no-network/no-production-charge execution; default capability
   governed by plan and valid authenticated authority, not a product env switch.
   Require real PG/HTTP fixtures for foreign project/tenant/role, Testing vs
   Production separation, token revocation, signed simulated event,
   pagination, retention and no real network or Go billing.
4. CLI browser login migration and runtime promotion is a coordinated separate
   source candidate. No duplicate CLI files or historical migration renaming
   here, no public CLI release before live endpoint proof.
