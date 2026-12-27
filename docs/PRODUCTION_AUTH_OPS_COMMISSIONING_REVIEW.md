# Reviewed combined auth and Ops commissioning

This **source-only review** joins the dormant auth/paid-security/CLI writer
schema with the restricted operator fleet aggregate. It does not activate
SAML, passkeys, CLI device issuance, commercial billing or customer routes.
No database, role, secret, host module or production route is changed by CI.

## Exact scope

- 22 forward Django migration nodes are preserved byte-for-byte from the
  previously reviewed auth history (20 immutable historical nodes plus the two
  reviewed empty ordering/join nodes). Ordered manifest-entry SHA256:
  `f6e70b23d7477889092d40ef9d5f7ebe45a9419bbaf2a5669135c2e133f4ac46`.
  The only new package marker is the exact empty security migrations
  `__init__.py`. Old runtime inserts remain compatible across the atomic
  forward transaction; exact defaults, dormant auth table/sequence ACLs,
  existing backup role and legacy RLS must pass before and after.
- The offline Ops SQL is exactly the reviewed one-function
  `hookstride_ops` schema, with no data tables, no direct Go schema usage or
  other application privileges for its distinct reader, and no changes to
  prior Go runtime ACLs. SQL SHA256:
  `75e0dc886cc1d578d4fe33514ee9d9f56192faf05f2a1c8e3b8f72acf16831ef`.
  Exact PostgreSQL-rendered definer SHA256:
  `76787cc0cecce8be47ea5b4c441ed594da90ed93cc44d033f5cdf8827b9f1650`.
- No generic SQL execution, destructive migration, new database, product
  feature switch, payment authority or publisher privilege is introduced.

The mandatory isolated hosted history workflow rehearses fresh SQLite and
actual PostgreSQL main/DEV prefixes. A separate actual full Django/Go
schema fixture on the combined review branch verifies the exact protected
auth post-catalog as the non-superuser schema owner, TLS backup reader
access to the new auth tables/sequences with no writes/Go/Ops access, TLS
Ops reader access to only the bounded aggregate (all new auth objects and
seven existing Go invoker functions directly denied), unchanged existing Go
ACLs, pinned definer and scope-revocation negatives. These synthetic tests
are not live owner authority. The exact combined review branch also runs the
existing nonpublishing GitHub-hosted rootless production topology/backup restore
rehearsal; no registry credential or production Docker access is permitted.

## One future protected owner action

Only after exact source approval, actual immutable artifact publication and
verified healthy serving revision:

1. Inspect the live existing database/old graph, exact legacy RLS, backup
   table and sequence default grants, absence of new auth objects, existing
   schema owner/target and no prior Ops reader/schema. Report only bounded
   nonsecret identities and booleans; stop on any drift.
2. Bind the exact ordered migration entries and reviewed evidence to the
   real serving/candidate revisions in the root-protected forward manifest
   and proof. Separately commission only the distinct Ops role and one
   offline function using the existing admin/schema-owner separation.
   Prove actual verified TLS/channel binding, exact target, function hash,
   role isolation and negative direct/wrong-target access; no existing role
   permission changes. Store only the new API reader's private DSN and
   exact target in the root-protected, revision-bound profile/proof.
3. Install the independently reviewed compatible controller module pair
   under the existing writer lease, preserving prior exact module recovery
   and using a staged no-write shadow. The currently installed prior
   controller refuses the new source marker/offline SQL until this reviewed
   transition. The combined controller also refuses staging unless both
   exact owner authorities are present. The ordinary timer is unchanged.
   The next normal rollout independently verifies the candidate read-only
   Ops receipt, exact forward migration plan and post-catalog before
   switching the existing healthy route.

No step authorizes itself from candidate source or CI. The live sequence
default/backup posture, actual owner role/schema/profile creation, root
module installation and forward DDL require separate exact owner approval.
