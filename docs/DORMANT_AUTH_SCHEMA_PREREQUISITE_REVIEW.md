# Dormant authentication schema prerequisite — review only

This source candidate does not mount SAML, issue a SAML session, enable Testing
in production, add a passkey recovery route, activate an entitlement, or call a
payment provider. It deliberately stages the exact existing DEV authentication
schema histories, without copying DEV authentication/runtime wholesale.

- Controlplane: exact 0014 login method, 0015 SAML login method and 0016 opaque
  public identity; exact reviewed 0014 legacy overlap defaults and 0017 join
  from #1240. These names are unchanged. The later DEV 0017 paid security epoch
  remains separate; when it is promoted, retain both 0017 identities and a new
  empty join instead of renaming either historical migration.
- Security: exact 0001–0006 configuration, dormant SAML proof/session, membership
  revocation, recovery credential and domain schemas. Approved enterprise
  contract reference requires exact billing 0006 only; no commercial data,
  paid-plan epoch, checkout or billing runtime is added. No security 0007 paid
  Team authority is included. A new forward-only security 0007 revocation\n  search-path hardening migration retains the immutable historic 0003 trigger\n  identity; future paid security 0007 uses its distinct existing identity and\n  an empty join. The separate DEV billing 0007 notification
  metadata is not part of this review.
- Existing control token issuance stays ordinary whrctl, rejects the distinct
  whrsam bearer family and additionally rejects SAML-labelled rows even if a
  malformed ordinary-family hash matches. No identity-only SAML acceptance.

The isolated PostgreSQL service tests the existing main auth prefix
(controlplane 0013 / billing 0005) and the exact earlier DEV auth prefix
(controlplane 0016 / security 0006 / billing 0006), not the later complete DEV
runtime history. Both converge on the unchanged reviewed join and the dormant
schema. Tests prove old ordinary credentials and writers remain valid, legacy
overlap defaults permit omitted fields, existing assigned public IDs and
synthetic SAML session rows survive, membership revocation trigger prevents
resurrection, restricted invoker without real binding permission fails closed,
malicious temporary relation and search_path cannot divert the real update,
security hardening downgrade is refused, old pilot grant cannot be set, the distinct or mislabeled bearer
is denied, no contract is created, and no actual SAML route is mounted.

The public identity migration assigns immutable opaque IDs and intentionally
refuses reverse migration; test rollback refusal and retain the database table
while reverting compatible app code, rather than deleting assigned IDs.
Production database DDL, old-writer overlap and protected rollout require
separate exact approval/evidence. No real database was accessed by this test.

Next: compose the exact signed protocol/MFA and default-deny SAML session
workspace boundary with current main control/auth models, retaining immutable
historical IDs and any reviewed plan entitlement updates. Then compose Testing
runtime with separate Testing models, scope, no-network/no-billing guarantees,
actual PostgreSQL and HTTP tests, and default availability on supported
canonical deployments without a feature environment switch.
