# Routine application release scope

The installed host controller verifies the exact current-main CI result and
immutable image receipts, then stages the Django and Go peers and uses its
existing journal, health checks and rollback transaction. Application file
names are not host configuration. The application scope classifier admits
ordinary code, assets, dependency locks and source-only tooling
without a per-file host hash update for ordinary application code.

## Boundaries

- This does not install or update a host controller, change a timer, change
  credentials, or authorize a production deployment. The controller and its
  new `production_application_scope.py` companion must be installed together
  through the separately reviewed operator procedure.
- Django migration history remains immutable. The existing candidate schema
  validator, exact reviewed manifest where required, database identity,
  compatibility checks and rollback checks remain in force. This change does
  not authorize destructive or arbitrary migrations.
- Go production SQL still requires the exact protected forward manifest and
  compatibility proof. A filename alone never authorizes SQL execution.
- Docker/Compose, deployment definitions and the CI/release workflows are
  separate infrastructure changes. They are not silently applied by an
  application rollout. Changing a controller source file in the repository
  does not install it on the host.
- Security-sensitive settings, ownership/authority code and runtime-imported
  policy modules retain the existing guarded review path. The exact offline
  artifact exceptions remain checked against immutable source blobs. Changing
  those files is not equivalent to an ordinary application code change.

## Verification

Run the production controller unit tests with
`python3 -m unittest discover -s scripts/ops -p 'test_production_*.py'`.
Exercise a code-only release, additive migration validation, an unreviewed
Go SQL refusal, health failure and rollback in the isolated full-stack lab
before commissioning this controller. Install the reviewed controller and
companion atomically, verify their hashes, and retain the previous version
for rollback. Restore the rollout timer only with explicit owner approval
after the host-side preflight and rehearsal pass.
