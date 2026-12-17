# Permanent production stack admission — implementation ledger

This work extends the existing Release 2 private production topology (#899),
not a new production deployment authority. Parent revision 8bed5cc is a
draft candidate, not an accepted live release. Keep this PR dependent until
#899 and its base are accepted; coordinate with the existing Release 2 owner.
Do not merge these stacked changes to main or deploy the scripts directly.

The first permanent-controller slice pairs the Django, Go and Go egress
receipt from the same successful exact main CI run and attempt. It reuses
existing R2 checksum and job admission functions, requires R2 for Django,
and uses the existing latest-main discovery recheck to reject a race,
missing or mismatched receipt. The previous Django-only controller remains
unchanged. No route, network, credential, schema or live state is modified.

Remaining permanent deployment requirements:
- Install a trusted, reviewed stack-aware host transaction under the existing
  hookstride-api-rollout service, timer and writer lease. No second controller.
- Establish restricted persistent database roles, production target pin,
  TLS gateway, filtering egress and private commissioning. Validate actual
  current runtime settings; do not inherit staging configuration.
- Stage immutable complete runtime image sets; verify per-role identities and
  compare full commit trees. Support ordinary additive schema migrations under
  the existing writer lock after old/new compatibility rehearsal and backup
  recovery verification. Block unclassified destructive changes.
- Journal schema and runtime transition separately, preserving forward-only
  admission authority and billing grants. Drain or hand over claims safely,
  atomically switch the public route, verify origin/edge revision and delivery,
  retain safe rollback generation; no volume deletion or database downgrade.
- Demonstrate initial commissioning and two ordinary successive main merges,
  one Go change and one backward-compatible Django migration, through the
  identical installed controller without manual per-release configuration.
  Record actual live delivery, quota, ownership and rollback evidence. A
  disposable interrupted-rollout exercise is necessary but is not live proof.

The architecture is incomplete until operational acceptance. The admission
unit tests prove input and identity checks, not production commissioning.
