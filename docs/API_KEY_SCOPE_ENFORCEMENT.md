# API key scope enforcement inventory

This inventory describes the repository authorization contract. It is not a
production deployment or database RLS verification.

| Scope | Credential-aware handler coverage |
| --- | --- |
| `events:write` | Go event intake and fan-out admission and writes; Django legacy event submission/fan-out |
| `events:read` | Go list/detail/dead-letter and replay receipt visibility; Django legacy event and inbound-message history |
| `events:replay` | Go single replay, admission and transactional replay checks; Django legacy event replay and inbound redispatch |
| `destinations:read` | Django legacy destination collection/detail and delivery-contract GET |
| `destinations:write` | Django legacy destination creation/edit. Does not imply deletion, rotation, or delivery-contract writes |
| `sources:read` | Django legacy incoming-source list/detail |
| `sources:write` | Django legacy incoming-source create/update. Does not imply secret rotation |
| `routes:read` | Django legacy rule and binding reads |
| `routes:write` | Django legacy rule and binding writes for the explicit mapped methods |
| `metrics:read` | Go event statistics and window metrics; Django legacy delivery and ingress metrics |
| `alerts:read` | Vocabulary only for project API keys. Control-plane alert reads use control-token membership |
| `alerts:write` | Vocabulary only for project API keys. Control-plane alert writes use control-token membership and role |
| `usage:read` | Django legacy project and quota usage reads |

Django legacy scope mappings apply only where the legacy API is enabled and
uses project-key authentication. Dashboard/control-plane sessions, Go private
dashboard history credentials, and polling-consumer credentials are different
audiences; they are not additional user-facing scopes. The Go private
dashboard history projection carries explicit events/metrics read grants.
Private payload preview requires the exact project dashboard credential.
Legacy project keys retain their documented existing behavior; no write-
implies-read, wildcard, or new handler mapping is introduced. A route with
an explicit project/account binding must match the authenticated key's
project/account, in addition to checking the operation scope. Project-relative
legacy routes continue to derive scope from the key.

The development activation supports independent `events:read` and
`events:write` grants under the existing whrks-v1 capability. A newer
whrks-v2 compatibility receipt also permits `events:replay` and
`metrics:read`, individually or in any exact combination with those two
event scopes. The catalog advertises the wider set only after both the
current public dev edge advertises its v2 header and the private exact-project
capability confirms the validated widened database constraint, current
publisher generation and commissioned Production-mode development authority.
An older publisher does not attest that generation; it can continue using
the original v1 path. All other explicit scopes remain fenced until their
actual v2 endpoints and credential checks are available, including the five
separately staged operations below. Actual production and Testing issuance
remain unchanged and disabled.

The new scoped credential family is `whrks_`, distinct from existing
`whrk_` keys and private control/history/consumer credentials. Its Go
projection uses a domain-separated digest of the stored raw-key SHA-256;
old binaries reject the new family, and an old publisher copying the
untransformed digest cannot accidentally give a new token legacy access.
Django and Go enforce immutable project and exact grants in their databases;
rotation preserves both, never accepts scope changes, and revocation flows
through the existing authoritative publisher. The scoped projection lease
expires after no more than two minutes without refresh, even when the
Django expiration is later. The event-key capability is denied if the
publisher generation is stale, ownership is unavailable, or public edge
has an incompatible revision. Do not confuse API key creation acceptance
with completion of the next configuration sync.

Rollback is fail closed rather than silent downgrade: revoke affected scoped
keys (in particular, all v2 grants before rollback to a v1 publisher) first and wait for publication and lease expiry before rolling back a
publisher or database migration; old publishers deliberately refuse projects
containing explicit grants. Never bypass either scope constraint, project
identity or exact runtime capability to force issuance. Direct SQL grants
outside disposable fixtures and production activation require separate
verified deployment approval. Existing legacy keys and unrelated plan
permissions are unchanged.

The listed alert grants are not project-key capabilities until endpoints
explicitly adopt that audience.

## Independent high-impact permissions (not issuable)

The five staged grants below can be tested with fenced, disposable fixtures.
They are not added to the 13 public scopes or returned by the catalog. The
remaining polling operation is not recognized as a project-key grant. Both Django and Go reject issuance of these staged independent grants.

| Permission | Existing handler and authorization |
| --- | --- |
| `secrets:rotate` | Staged Django POST grant for existing destination and source signing-secret rotation; handlers retain project-bound object lookup. General writes do not grant rotation. No Go rotation route or public scoped issuance. |
| `events:bulk-replay` | Staged Go grant checks both admission and each item’s transaction. Single replay does not imply bulk, and bulk does not imply single. Legacy project keys retain existing bulk access. The Django control route separately checks membership, role and plan. |
| `events:export` | Staged Go GET-only v2 route requires a nonlegacy project credential with this exact grant. List and detail queries bind to the same key project and transaction. Regular history readers and legacy full-project keys cannot use the new route. Existing private dashboard export and its separate audience are unchanged. |
| `transforms:write` | Staged Django PUT/PATCH grant permits only payload format and field map. It cannot write receiver credentials/auth mode; destination-write keys do not imply transformations. Destination ownership and plan checks remain enforced. Role-checked control API and legacy full-project behavior are unchanged. |
| `destinations:test` | Staged Go POST-only v2 route requires an explicit nonlegacy grant at admission and transaction, with one fixed test event and a project-owned active destination. It cannot send arbitrary events or accept a custom body or receiver URL. Existing role-checked dashboard test flow is unchanged. |
| `polling:manage` | Polling provisioning and consumer credential lifecycle are private management operations. Polling diagnostics and scoped worker leasing/ack are not management authority. |

Full project access is never workspace/account administration, MFA administration,
billing administration, or access to another project. Django's project-key
authentication now allows legacy keys only on an explicitly enumerated project
operation; account/control operations continue to require control-session
authentication and role checks. No new scope identifier is issued by this change.
