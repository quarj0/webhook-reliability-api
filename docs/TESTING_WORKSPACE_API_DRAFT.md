# Isolated persistent Testing API

Only the API-dev URLconf mounts these routes. Its server-side feature setting
defaults to off. No Production Compose, control-plane URL or Go datastore is
changed. Testing projects use the existing Account and canonical active
AccountMembership; their IDs are not present in the generic Production
Project table. This prevents all generic Production project lookup paths
from accidentally acquiring Testing authority. Client architecture can keep
a shared project-facing interface but must dispatch by authoritative mode.

- `GET/POST /control/v2/testing/workspaces/{workspace_id}/projects/` lists
  actual projects or creates `{name}` (active owner/admin; up to five).
- `GET/PATCH/DELETE .../projects/{project_id}/` gets, renames `{name}`, or
  deletes a Testing project (current name confirmation, owner/admin).
- `GET/POST .../projects/{project_id}/simulations/` reads bounded metadata
  (`?after=...`) or submits a simulated result (`{request_id}` UUID only,
  developer or owner/admin). Retries return the same active result. No
  payload, claimed delivery, real destination, or provider secrets.
- In every request Django scopes by authenticated user, active workspace,
  active membership, exact Testing project and action role. No scope is
  recovered from UI state. Disabled or foreign resources do not fall back.

History becomes invisible at its exact 48-hour cutoff. The API-dev Celery
beat schedules an independent, bounded purge every five minutes for expired
metadata, including inactive workspaces and after the API is toggled off.
Physical deletion is asynchronous and backlog/outage can delay it. Route
enablement requires a working API-dev worker and beat, verified disposable
credentials, and dashboard BFF integration before hosted rollout.

No browser mock or real network action is implemented by this API. Testing
source/destination/routing configuration, actual simulated attempt
execution, frontend BFF/UI hookup and signed-in staging acceptance remain.
Do not treat this API as commissioning for live provider callbacks.
