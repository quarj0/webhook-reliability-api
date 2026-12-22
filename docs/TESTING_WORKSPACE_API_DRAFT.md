# Isolated persistent Testing API

Only the host-verified backend development runtime can mount and enable
these routes. Its server-side feature setting defaults to off. No Production
Compose, active control-plane URL, or Go datastore is changed. Testing projects use the existing Account and canonical active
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
metadata, including inactive workspaces and after the API is toggled off.
Physical deletion is asynchronous and backlog/outage can delay it. Route
enablement requires a working staged Django worker and beat, verified disposable
credentials, and dashboard BFF integration before hosted rollout.

No browser mock or real network action is implemented by this API. Persistent Testing resources, isolated simulated execution and recovery rehearsals are exposed through the authenticated dashboard BFF. Commissioning remains a global infrastructure prerequisite, not a customer-specific feature license.
Do not treat this API as commissioning for live provider callbacks.


## Coolify staging rehearsal

The existing source and registry Django staging variants share these values
over the API, worker and beat. They do not alter DATABASE_URL, legacy
HOOKSTRIDE_API_DEV, or the Go stack. All are default-off on a blank deployment.
Commission the verified backend-dev deployment globally; each active workspace must independently pass normal membership, role and resource-plan checks:
- HOOKSTRIDE_TESTING_WORKSPACE_STAGE=coolify-backend-dev
- HOOKSTRIDE_TESTING_WORKSPACE_SIMULATION_ENABLED=1
- DJANGO_ALLOWED_HOSTS must include `api-dev.hookstride.com`. The exact
  frontend Worker host `hookstride-dev.quarjoba.workers.dev` and approved
  internal hosts are optional; the frontend host alone, another Cloudflare
  Worker, a wildcard or a production host are rejected.

First prove the staged runtime maps both variables on the Django API,
worker and beat using Docker Compose's render-only acceptance fixture.
After authorized deployment, verify the ordinary dev health routes, multiple independent authenticated workspaces' persistence/expiry, cross-workspace denial, no Production project or event writes, and the
worker/beat purge. Turn off the API flag without removing the staging marker
so cleanup still runs; remove the marker only after the intended cleanup.
No existing Coolify app or host was changed to exercise these checks.
