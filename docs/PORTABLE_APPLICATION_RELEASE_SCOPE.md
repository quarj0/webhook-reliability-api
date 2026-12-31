# Routine application release scope

The installed host controller verifies the exact current-main CI result and
immutable image receipts, stages Django and Go peers, and uses its existing
journal, health checks and rollback transaction. Routine application code and
assets do not require per-file host hash updates.

## Build-context isolation

The Django and Go Docker build contexts exclude offline draft SQL and the
observation renderer; the Django context also excludes the independently
deployed Cloudflare monitor. The controller verifies the exact ignore files,
Dockerfiles, CI workflow and build scripts, and rejects Dockerfile-specific
ignore overrides before treating those paths as non-runtime. This replaces per-artifact
pins with a build-context contract. A change to either ignore file requires
separate review; production SQL is never excluded by the draft rule.

## Boundaries

- This does not install a host controller, change a timer, change credentials,
  or authorize a production deployment. The controller and its new
  `production_application_scope.py` companion must be installed together
  through the separately reviewed operator procedure.
- Django migration history remains immutable. The existing candidate schema
  validator, exact reviewed manifest where required, database identity,
  compatibility checks and rollback checks remain in force.
- Go production SQL still requires the exact protected forward manifest and
  compatibility proof. A filename alone never authorizes SQL execution.
- Docker/Compose, deployment definitions and CI/release workflows are separate
  infrastructure changes. They are not silently applied by an application rollout.
- Security-sensitive settings, ownership/authority code and runtime-imported
  policy modules retain the existing guarded review path.

## Verification

Run the production controller unit tests with
`python3 -m unittest discover -s scripts/ops -p 'test_production_*.py'`.
Exercise a code-only release, additive migration validation, unreviewed Go SQL
refusal, build-context isolation, health failure and rollback in the isolated
full-stack lab before commissioning this controller. Install the reviewed
controller and companion atomically, verify their hashes, and retain the
previous version for rollback. Restore the rollout timer only with explicit
owner approval after host-side preflight and rehearsal pass.
