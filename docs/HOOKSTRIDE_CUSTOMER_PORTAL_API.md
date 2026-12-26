# Customer portal backend v2 (draft)

This API provides merchant security configuration and server-enforced
plan-based white-label branding, not new prices, a workspace allowlist or a
release switch. Production HTTP destinations
retain their existing project quota, signing, reachability and delivery rules.
No frontend code or live customer state is included.

## Merchant administration

Use an existing owner/admin control-plane credential, subject to its existing
MFA and workspace SAML scope. Paths are rooted at
`/control/v2/projects/{project_id}/`:

- `PUT portal/config/`: exact HTTPS embedding origins (one to ten), plain
  brand name, six-digit accent color, and up to 100 explicit event types.
  Brand customization requires an active Flex/Team purchase or an actual
  approved current Custom/Enterprise contract, independent of legacy global
  entitlement rollout settings. Free retains the standard Hookstride
  brand and indigo accent (#4f46e5); a new custom-brand write returns
  403 PLAN_FEATURE_REQUIRED / white_label_portal. A dormant paid brand is
  retained on downgrade: standard branding edits still allow origin/type
  changes but never overwrite dormant branding. The effective metadata also
  includes the current workspace logo revision (or null). No remote image fetching,
  arbitrary HTML/CSS, wildcard origins or DNS ownership claims. Removing origins revokes their existing sessions;
  removing event types removes matching subscriptions.
- `PUT portal/logo/`: active paid owner/admin only, with an existing
  portal configuration in that exact project. Send raw noninterlaced 8-bit RGB/RGBA PNG bytes
  (`Content-Type: application/octet-stream` or `image/png`);
  no filenames, image URLs, SVG, animation, multipart or arbitrary HTML.
  Source and canonical PNG are each capped at 256 KiB; width/height are
  at most 512 pixels. Convert JPEG, indexed/color-key transparency, and other
  formats to explicit RGB/RGBA PNG in the client. Metadata is discarded
  without decompressing it; CRCs, chunk order, raster stream length and filters
  are validated and image data re-encoded with bounded standard-library zlib.
  Success returns
  `{logo_revision, width, height, content_type:"image/png"}`.
  A workspace shares one current logo across its configured production portals.
  Identical normalized bytes keep their version; replacement rotates the
  revision and immediately denies the previous version.
- `GET portal/logo/{logo_revision}/`: read the current paid workspace
  logo with the same owner/admin authorization. Response is canonical PNG
  bytes, private/no-store, nosniff, never a user-hosted redirect.
- `DELETE portal/logo/`: remove the workspace logo and invalidate the
  current revision. This remains available to a downgraded owner/admin
  for data removal. Logo upload/replacement/read never works for Free.
- `POST portal/bindings/`: immutable exclusive assignment of an existing
  **dedicated** HTTP destination to an opaque merchant customer reference.
  Optional receiver origin allowlist delegates credential-free HTTPS URL
  updates. The merchant is responsible for assigning a destination that
  belongs to this customer and for draining prior traffic before assignment.
  A revoked destination binding cannot be reassigned; create a new
  destination for another customer. Event history before binding is excluded.
- `GET portal/bindings/?offset=0`: paged inventory; optional
  `event_type=invoice.paid` returns currently subscribed active bindings
  and destination IDs. Merchant publishers resolve this registry before
  publishing. Standard explicit destination sends remain explicit; this is
  not an automatic fanout/transform/filter of otherwise unrelated traffic.
- `DELETE portal/bindings/{binding_id}/`: permanently revoke access without
  deleting the merchant's destination.
- `POST portal-sessions/`: supply binding ID, exact approved embedding origin,
  explicit scopes and optional TTL (60–3600 seconds, default 900, capped at
  issuer expiry). Returned opaque `whpor_` bearer is shown only once.
  Merchant server must authenticate its customer before issuing this grant;
  never ship the control token or project key to browser JavaScript.
- `GET portal-sessions/`: paged grant metadata (never raw token or digest).
- `DELETE portal-sessions/{session_id}/`: immediate grant revocation.

## Customer audience

The distinct credential is accepted only at `/control/v2/portal/`.
Send `Authorization: Bearer whpor_...` and the exact configured
`Origin: https://merchant.example.com`; Origin is a browser boundary
and **not** a substitute for bearer authentication. OPTIONS returns no
customer data. Bearers are SHA-256 hashed at rest, never URLs, cookies,
project API keys or account permissions. Responses are private/no-store.
Every request checks the current issuer, MFA/SAML trust, role, exact workspace,
project, binding, HTTP destination, origin, grant expiry and scope.
Tokens are not renewable by a customer. Explicit revocation and removed
origins never resurrect grants.

- `GET session/`: current effective brand name, accent, logo_revision (or null), white_label_available,
  expiry and granted scopes. Every session read re-resolves actual current
  workspace eligibility under its project lock; stale grants, quotes, other
  workspaces, cancelled purchases and expired agreements cannot yield
  premium branding. Existing customer credentials still have their original
  ordinary scoped capabilities on a downgrade.
- `GET logo/{logo_revision}/`: customer portal bearer plus exact authorized
  Origin; same current issuer, MFA/SAML, workspace, project, destination, session
  and paid-entitlement checks as `session/`. Only the current logo for the
  authorized project's workspace is readable. The frontend must use authenticated
  fetch, then a local Blob URL for rendering (revoke on change/disposal); never
  embed bearer tokens in image URLs. Every response is private/no-store; an old
  revision, disabled plan, expired session or foreign workspace is denied.
- `GET destination/` (`destinations:read`): safe URL projection and selected/
  approved event types; no URL credential, signing secret or receiver auth.
- `PATCH destination/` (`destinations:write`): approved receiver origins
  only, HTTPS without credentials/query/fragment; normal public URL and
  reachability validation. Refuses any mTLS or private receiver credential.
  Returns saved configuration, not a claim that asynchronous Go projection
  has already completed.
- `PUT subscriptions/` (`subscriptions:write`): replace selected event types
  with subset of the merchant's explicit catalog.
- `GET events/` and `GET events/{event_id}/` (`events:read`): exact bound
  destination and binding time cutoff; 50 results/page, bounded offset,
  no tenant-wide count, raw payloads, response body, headers, idempotency
  keys, source information or signing credentials. Go history uses the
  existing private authenticated query and verifies destination and
  timestamp before returning fields; legacy Django history is scoped by
  the same binding. No public fallback.
- `POST events/{event_id}/replay/` (`events:replay`): request UUID, durable
  source binding, project-specific Go quota/replay authority; retry with
  same UUID. Fails closed when canonical replay authority is unavailable.
- `POST test/` (`test:send`): request UUID and subscribed event type;
  fixed JSON marked as a portal test, never arbitrary customer payload.
  Uses separately reviewed keyless Studio signed private intake authority
  with exact project/workspace/destination/handoff receipt. This endpoint
  returns 503 until that independent authority is present and commissioned
  (branch `feat/native-studio-session-authority-20261222`); never borrows a
  project key or simulates delivery success. Existing quota/rate limits
  apply. A 202 is intake acceptance, not delivery success.

Merchant operations are capped per authenticated actor; customer requests
are bounded by address and verified binding, with stricter writes. The
merchant's existing workspace audit records issuance, revocation, config,
subscription changes, destination update, replay and accepted test;
the issuing actor is explicitly tied to the session and no raw token,
receiver URL or payload is logged. Paid branding entitlement uses the existing purchase/contract
authority; it cannot create or change a commercial purchase, invoice, plan
price, quota, customer grant or payment. Future customer-owned custom domains or automatic
publisher fanout require a separately approved product/security contract.

Before deployment, review actual Go integration with the exact Studio
authority and replay branch, hosted CI, migration/rollback ordering
(including compatible account erasure), and scope/credential abuse.


## Logo storage and rollout

The isolated API persists only one replace-in-place canonical PNG in PostgreSQL
per workspace (one-to-one key, database size and dimension constraints).
No object-storage account, bucket, provider API calls or paid storage product
are introduced; all reads are protected and metadata queries select only the
revision, not the blob. Maximum live raster bytes for 1,000 workspaces are
about 0.26 GB (10,000 workspaces about 2.62 GB), exclusive of PostgreSQL
TOAST, index, WAL and backup overhead. This small direct storage avoids external
credentials/orphan cleanup. Revisit private object storage with a separate
audited migration if measured scale warrants it. Merchant logo writes have
their own per-user rate cap; customer reads reuse portal session limits.
The stored logo is suppressed, not exposed, while any purchase/contract is
inactive; optional owner deletion and workspace erasure remove it.

The migration is additive and must be reviewed with the portal foundation
before deployment. This work does not enable Cloudflare hostnames, issue
commercial agreements, or modify frontend branding.
