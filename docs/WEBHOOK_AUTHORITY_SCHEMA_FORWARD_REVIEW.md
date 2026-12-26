# Scoped key, signing and polling schema forward review

This is a schema-first review candidate only. It does **not** activate
scoped credentials, Standard Webhooks signing, polling, new auto-replay
policies, paid features, or any public API route. Current main application
methods, existing legacy auth/issue/rotation, publisher contract and Go
restricted grants are unchanged. Model declarations match the staged schema;
the old runtime must be retired before admitting any newly representable
rows. In particular the current production publisher refuses scoped grants,
and old key issuance remains disabled.

The six exact reviewed DEV migrations 0021–0026 and the two prior reviewed
#1240 compatibility nodes retain their file identities and Git blobs. No
migration is rewritten or renumbered. The legacy overlap node installs only
the old-compatible integer default for usage (zero); the join node is empty.
A future separately approved native payload compression migration may have
the same numeric prefix in a different immutable filename; join those
histories with a new empty leaf, never rename an applied migration.

The existing CHECK transitions are specific, not permission to execute arbitrary
constraint drops. Review and pin the exact migration source/Git digest,
previous constraint identity/definition and target constraint/trigger
postconditions. The scoped-key path replaces the legacy-null-only CHECK,
installs the immutable key identity trigger, widens the exact event-scope
CHECK and then installs the canonical sorted-unique thirteen-scope function
and CHECK. The transport path replaces HTTP-only with exact HTTP/polling
shape, installs immutable transport and commissioned production epoch trigger.
The signing and auto-replay additions retain legacy defaults with bounded
choices/checks. Old rows remain legacy and no existing grants are inferred.

The hosted isolated PostgreSQL 18.7 fixture tests actual independent main and
DEV **webhooks migration histories**, model parity, original keys/receiver
and usage preserved, old ORM create/revoke/delete/default writes, malformed
and cross-scope rejection, no old application scoped issue/publisher grant,
and actual reverse plans refusing narrowing of resource scopes, polling
and Standard keys while new rows exist. All newly representable records
are disposable synthetic data; neither a complete DEV deployment nor a
claim of active production functionality. Do not attempt rollback after
new runtime writes, and never reset or drop a deployment database. The
normal controller must independently support the exact reviewed named
constraint transitions and provide real forward-install proof. No customer,
payment, provider, route, certificate or runtime mutation is authorized.
