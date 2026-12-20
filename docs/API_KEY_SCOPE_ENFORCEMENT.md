# API key scope enforcement inventory

This inventory describes the repository authorization contract. It is not a
production deployment or database RLS verification.

| Scope | Credential-aware handler coverage |
| --- | --- |
| `events:write` | Go event intake and fan-out admission and writes; Django legacy event submission/fan-out |
| `events:read` | Go list/detail/dead-letter and replay receipt visibility; Django legacy event and inbound-message history |
| `events:replay` | Go single/bulk replay, admission and transactional replay checks; Django legacy event replay and inbound redispatch |
| `destinations:read` | Django legacy destination collection/detail and delivery-contract GET |
| `destinations:write` | Django legacy destination creation/edit and delivery-contract PUT/PATCH. Does not imply deletion or rotation |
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

Scoped issuance remains deliberately unavailable in the catalog, API and
database constraints. Do not remove these fences solely to expose the scopes
in the UI. Issuance requires a separately verified cross-stack rollout, with
scope-safe key creation/rotation, propagation, rollback, environment isolation,
and functional/disposable database coverage for each operation supported.
The listed alert grants are not project-key capabilities until endpoints
explicitly adopt that audience.
