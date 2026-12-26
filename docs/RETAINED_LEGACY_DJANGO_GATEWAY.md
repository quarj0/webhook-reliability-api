# Exact retained legacy Django gateway compatibility

The commissioned runtime retains (does not stop or replace) the Django database
gateway during ordinary data-plane and Django releases. The owner's observed
gateway source was exactly the archived `4552257e5bde3a27531fddf874589ad0f4b36532`
source SHA256 `3279925ec4788f6cb8d08ca97ea9139d1e8c998176abe55bbdb6a448967b9847`.
The old serving and candidate Django image source and retained Go gateway were
all `3c78cc5d37eb86699dfbe4d23df69cf0cd048486a8ff7cfd3cb7533368d20e8a`,
psycopg 3.3.5 and libpq 180006. Exact source comparison: the only changes are
signal-driven accepting/drained shutdown, not forwarding, limits, startup,
configuration parsing, TLS or gateway health checks.

The default compatibility rule remains exact signature equality. The historical
exception requires the exact known legacy and current source/library signatures
and both live application generations during runtime-v2 preflight. It also
requires a live read-only restricted publisher TLS connection (verify-full,
channel binding required) via the reviewed fixed worker gateway address, checking
the exact DSN login and both PostgreSQL session/current user plus restricted role
attributes. Startup role impersonation is refused, including a real disposable
instance where a different login sets the publisher role. Unknown source or library drift requires separate
review, never a generic compatibility override. The immutable runtime journal
and serving generation constrain later committed/rolled-back verification when
one API has been retired; the Go gateway retains its strict signature equality.

The disposable hosted PostgreSQL fixture fetches and verifies the historical
source, verifies the current source hash, and exercises both real TCP relays
with a restricted login, scoped RLS, SCRAM channel binding, verified TLS hostname,
connection cap, rejected writes, rejected wrong TLS identity and normal recovery.
No production database, customer, credentials, or provider operations are used.

The retained Go gateway still requires the exact fixed topology, gateway script,
psycopg/libpq versions, CA and live `--check`. Its source database binding compares
only canonical direct PostgreSQL URIs: exact effective database, credentials,
host/port, explicitly verified TLS mode and CA, no route aliases or unknown or
duplicate parameters. Lowercase direct scheme is required; ambient PGPORT,
service, source-address, startup-option and client TLS override values are
checked to prevent a different effective target. Equivalent percent
encoding/query ordering is accepted;
actual libpq parsing and negative identity/scope/TLS cases are tested. No password
or user change is authorized by this comparison.

This profile is **retained only**, not permission to terminate or replace the
legacy gateway. A future separately reviewed maintenance/replacement procedure
must fence and drain its exact worker consumers, verify all active sessions fully
closed, preserve the gateway's fixed address, CA, upstream and role isolation,
prove the replacement's actual TLS and healthy worker path and supply recovery
evidence before removing the old gateway. After actual replacement with the
current exact source, the strict default applies without the legacy exception.
