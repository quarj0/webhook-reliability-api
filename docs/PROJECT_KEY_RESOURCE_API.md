# Scoped project resource API (v2)

This contract is a separate resource-management audience, not a dashboard login
or operator administration API. Every operation requires a matching project
UUID and exact explicit scope. A write grant does not imply read. The
`whrks_` credential is passed as `Authorization: Bearer <key>`. Legacy
full-project API keys and dashboard access tokens cannot use this audience.
Go delivery, ingestion and event metrics keep their existing canonical v2 URLs.

The dedicated path prefix is `/control/v2/project-api/{project_id}/`.

| Operation | Path relative to prefix | Required scope |
| --- | --- | --- |
| GET | destinations/ | destinations:read |
| GET | destinations/{destination_id}/ | destinations:read |
| POST | destinations/ | destinations:write |
| PATCH | destinations/{destination_id}/ | destinations:write |
| GET | sources/ | sources:read |
| GET | sources/{source_id}/state/ | sources:read |
| POST | sources/ | sources:write |
| PATCH | sources/{source_id}/ | sources:write |
| PATCH | sources/{source_id}/state/ | sources:write |
| GET | routes/ | routes:read |
| POST | routes/ | routes:write |
| PATCH, DELETE | routes/{route_id}/ | routes:write |
| GET | bindings/ | routes:read |
| POST | bindings/ | routes:write |
| DELETE | bindings/{binding_id}/ | routes:write |
| GET | alerts/ | alerts:read |
| PUT | alerts/ | alerts:write |
| GET | (prefix itself) | usage:read |
| GET | usage/ | usage:read |
| GET | source-metrics/ | metrics:read |

The project-detail response contains only the authenticated project's ID,
name, slug, environment, current active state and creation time. It does not
return workspace or account identity, membership, credentials or billing data.

All existing project, workspace, plan, runtime and lifecycle restrictions
continue to apply. Destination writes manage HTTP destinations only; creating
a destination returns its new signing secret once. Existing secrets, secret
rotation, polling credentials, automatic replay configuration and delivery
transforms are not granted. Source writes cannot rotate secrets or delete
retained history; creating a default route additionally needs routes:write.
Source volume and sorting require metrics:read. Alert writes only enable or
disable an existing verified owner-controlled failure-alert recipient; they
cannot create/change recipients, opt into paid notification purchases, or
impersonate an account. Historical v1 resource routes are not a fallback for
explicit management grants.

**Rollout fence:** issuance of all 13 normal project scopes requires the v3
validated database guard, current Go publication generation, public Go
capability header and dedicated Django v2 public edge receipt. Until then the
API catalog reports only the verified earlier subsets. Only workspace owners
may issue, extend or rotate alerts grants. No workspace allowlist is used.

## Rollback safety

The v3 publisher preserves the distinct scoped credential digest and exact sorted
grants. A downgrade to a publisher that predates resource-scope projection
cannot silently treat such keys as legacy full-access keys. Before downgrading,
revoke resource-scope keys and wait for the revocation projection to complete.
The reverse Django migration deliberately refuses surviving incompatible grant
sets rather than broadening their permissions; after revocation, remove expired
or revoked incompatible rows according to the ordinary retention policy.


## Environment-bound production readiness

The private production controller already pins public Go origins to
`https://api.hookstride.com` and the private dashboard origin to its exact
managed Go generation (`http://hookstride-prod-managed-go-api-<revision>:8088`).
Carry the canonical production inbound origin into the production publisher
configuration as part of the existing Go authority setup. Scoped issuance can
then become available only when both public production origins agree, the
private dashboard alias is production-bound, the project publication is
current, and the production Go and Django public v3 receipts match. The
development flag and development edge are not prerequisites for production
issuance. No customer workspace allowlist or separate production feature
toggle is necessary; missing or mixed-environment receipts deny issuance.
