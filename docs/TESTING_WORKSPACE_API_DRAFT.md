# Isolated persistent Testing API

Testing is available by default to active accounts on the verified backend-dev
deployment. There is no operator or workspace switch to enable it. Production
deployment, live control-plane URLs, and the Go datastore are unchanged.
Testing projects use the existing Account and canonical active
AccountMembership; their IDs are not present in the generic Production
Project table. This prevents all generic Production project lookup paths
from accidentally acquiring Testing authority. Client architecture can keep
a shared project-facing interface but must dispatch by authoritative mode.

- `GET/POST /control/v2/testing/workspaces/{workspace_id}/projects/` lists
  actual projects or creates `{name}` (active owner/admin; canonical workspace plan cap, separate from Production usage).
- `GET/PATCH/DELETE .../projects/{project_id}/` gets, renames `{name}`, or
  deletes a Testing project (current name confirmation, owner/admin).
- `GET/POST .../projects/{project_id}/simulations/` reads bounded metadata
  (`?after=...`) or submits a simulated result (`{request_id}` UUID only,
  developer or owner/admin). Retries return the same active result. No
  payload, claimed delivery, real destination, or provider secrets.
- In every request Django scopes by authenticated user, active workspace,
  active membership, exact Testing project and action role. No scope is
  recovered from UI state. Disabled or foreign resources do not fall back.

History becomes invisible at its exact 48-hour cutoff. The staged Django Celery
beat schedules an independent, bounded purge every five minutes for expired
metadata, including inactive workspaces. Physical deletion is asynchronous and
backlog or an outage can delay it. Verify a healthy Django worker and beat in
each deployment that supports Testing; the authenticated dashboard BFF is its
client.

No browser mock or real network action is implemented by this API. Persistent
Testing resources, isolated simulated execution and recovery rehearsals are
exposed through the authenticated dashboard BFF. Do not treat sandbox receipts
as evidence of live provider callbacks.


## Supported Coolify dev deployment

The source and registry staging manifests share the normal deployment
configuration across Django API, worker, and beat. Their configured
`DJANGO_ALLOWED_HOSTS` must include both `api-dev.hookstride.com` and
`hookstride-dev.quarjoba.workers.dev`. The only optional companions are the
approved internal hostnames `api`, `localhost`, `127.0.0.1`, and `[::1]`.
One host alone, wildcards, foreign Workers, and a mixed production/dev
configuration do not enable Testing. This check reads server settings at
startup, not HTTP request headers.
The old Testing stage and simulation environment flags are ignored. Neither a
customer plan nor a workspace ID changes runtime availability; authenticated
membership, role, and the existing Free/Flex/Team project caps still apply.

Render both staging manifests without any Testing flags and verify the shared
host configuration. After dev deployment, verify an authenticated project's
persistence, separate 48-hour retention, cross-workspace denial and scheduled
cleanup with disposable records. Rollouts and rollbacks do not migrate Testing
data to another database or send anything to real receivers. If a rollback
temporarily removes the cleanup schedule, keep Testing URLs unavailable on that
revision and restore normal cleanup when redeploying; expired history remains
filtered at read time in supporting revisions.

Do not assume support on the production API origin. Before providing Testing by
default there, prove the exact production v2 candidate has the isolated Django
tables, no live endpoint or Go-admission path for sandbox data, the scoped BFF
routes, a worker and beat running the bounded purge, capacity for the separate
48-hour records, and a rehearsed rollback that preserves retention. This change
does not activate production or alter credentials.
