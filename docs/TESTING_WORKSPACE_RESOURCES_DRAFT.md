# Isolated Testing resource lifecycle (follow-up to #1027 and #1025)

This slice extends the same explicitly commissioned backend-dev Testing
workspaces. No new Production data-plane routes, Go configuration, provider
credentials, hosted resource, external receiver requests, or billing changes
are made. The default is still off and the workspace allowlist is mandatory.

- Testing sources, receiver URLs, routes and API keys use separate tables
  referencing only TestingWorkspaceProject. For PostgreSQL, composite
  source/project and receiver/project foreign keys enforce exact route scope
  even outside the API. All authenticated writes lock canonical workspace,
  active role/session and Testing project.
- Provider options share only the compiled provider catalog names, not
  Production resources or provider-verifier credentials. No public provider
  verification is claimed. Receiver URLs are metadata for simulation: no DNS
  lookup, request, connection or delivery is performed.
- A persisted Testing route can use exact or trailing-wildcard event types,
  bounded typed conditions and envelope/raw/mapped transforms. Overlapping
  matches with conflicting mappings fail explicitly. No arbitrary code
  execution, expression evaluation or template execution is provided.
- Explicit Testing simulations resolve active routes or one exact receiver,
  generate scoped legacy HMAC or Standard Webhooks signatures over the real
  rendered body, and record the selected synthetic HTTP status. The response
  distinguishes simulation from network delivery. Preview body and headers
  are ephemeral, never stored. Metadata (real timestamps, receiver identity,
  route, body digest, bytes and simulated outcome) is retained for 48 hours;
  an idempotent repeated request with changed content is rejected. History
  is ordered newest-first and does not claim real live delivery, latency,
  provider verification or Production throughput.
- Testing keys use the independently generated `whtest_` audience and
  digest-only storage, with explicit read/write scopes and bounded expiry.
  They are not ordinary Go/Production keys and are not accepted at account
  or Production APIs. Issuance and rotation reveal a new key once; revocation
  is rechecked under the same project lock before each Testing operation.
- Destination signing material is encrypted with per-workspace/project/
  destination associated data using the deployment's existing encryption
  key. The raw secret is revealed once at explicit create/rotate only.
- Project/resource quotas are isolated (5 projects/workspace, 25 sources,
  25 destinations, 100 routes and 25 key metadata records/project; max 250
  retained simulation receipts, 10 matched receivers, 32 KiB input/64 KiB
  total preview). These do not consume Production quotas.

## APIs

All paths use the API-dev control plane under
`/control/v2/testing/workspaces/{workspace_id}/projects/{project_id}/`.

- GET `resources/`: scoped list and capabilities.
- POST `resources/{sources|destinations|routes|keys}/`: create.
- PATCH/DELETE `resources/{kind}/{resource_id}/`: edit/delete (keys are
  revoked on first delete, revoked records can be deleted explicitly).
- POST `resources/{kind}/{resource_id}/rotate/`: destination signing
  secret or Testing API key rotation, exact ID confirmation.
- GET/POST `events/`: dashboard-session simulation history/send.
- POST `recovery/{delivery_id}/`: explicit dashboard-session metadata-only
  retry/manual/automatic-policy rehearsal.
- GET/POST `key-events/`: same Testing-only history/send via the Testing
  bearer audience with required event read/write scope.

Metadata-only recovery rehearsal now extends this local slice: a separate bounded
attempt ledger supports up to five simulated retries, twenty explicit manual
rehearsals per receiver, and canonical Free/Flex/Team automatic policy caps
(0/3/10 per original event). Recovery requires later successful simulation
for the exact receiver; Team sweep is an explicitly requested rehearsal.
All attempts share the original event expiry and cascade on cleanup; no
raw payload, signature, retry job, network request or billing write occurs.
The actual automatic background scheduler remains unavailable.

Any external delivery, provider-native credentials, real automated retry
or payload replay, customer portal, live billing, or Production capability
remains unavailable in Testing. The UI must show unavailable rather than
mock data when a resource endpoint is not deployed. This is a separate
reviewed follow-up; no deployment or workspace grant is authorized here.

Actual disposable PostgreSQL acceptance includes cross-tenant and direct DB
route denial, key scope, rotation, revoke, Standard HMAC transform verification,
pause/resume/delete with history preserving its receiver snapshot, exact expiry
and cleanup, and no Production Event/Endpoint/source change.
