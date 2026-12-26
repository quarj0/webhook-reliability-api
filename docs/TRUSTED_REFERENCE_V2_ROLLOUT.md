# Trusted reference routing: development rollout and rollback

The public write-only callback is `POST /control/v2/incoming/register-reference/`.
Use its restricted registration bearer credential from your server. The key
fixes the source and destination. The caller submits only the reference.
Use the v2 project control endpoints to bind, retire, rotate or revoke.

A Go registration or retirement does not return success until the matching
Go database commits its scoped operation. On a 503, retry the same
operation. A registered UUID's tombstone prevents an older request from
reviving it. A subsequent intentional registration creates a new UUID.
An already accepted delivery is not recalled by deleting a binding.

**Provider boundary.** The managed Go reference mode in this rollout is Custom
HMAC only. Existing Django-managed Paystack, GitHub, Stripe and Custom HMAC
reference sources may use the v2 registration callback while their legacy
intake is enabled; the callback does not move or rewrite their existing
ingestion URLs or binding rows. Keep those deployed callbacks until each
provider's signed reference field, binding migration and repeat delivery have
been accepted. Shopify and other managed adapters keep their existing
event-rule behavior; this change does not enable trusted-reference mode for
them. Do not retire v1 for a still-unmigrated incoming source.

## Cross-stack validation

- There is no customer or per-workspace enable switch. After the canonical
  fleet schema and services are upgraded, the runtime discovers the feature
  automatically. In a mixed-version deployment the projector keeps reference
  source identities inert until the updated Go schema is present. For an
  emergency rollback only, explicitly set
  `HOOKSTRIDE_GO_TRUSTED_REFERENCE_ROLLOUT=0` on the Django and Go services.
- Once per environment, install a dedicated non-inherited login for the Django
  reference client. Give it schema usage and execute on the exact
  `trusted_reference_publisher_ready(uuid)`,
  `publish_trusted_reference_binding(uuid,uuid,uuid,uuid,uuid,uuid,text)` and
  `retire_trusted_reference_binding(uuid,uuid,uuid,uuid,uuid,uuid,text)`
  functions only. Do not grant table access, grant the internal assertion
  function, or use an owner, config-sync, ingress-writer, worker or dashboard
  credential.
- Configure the API-only `HOOKSTRIDE_GO_TRUSTED_REFERENCE_DATABASE_URL` in
  your secret manager with certificate hostname verification, and pin its
  target using the separately verified `HOOKSTRIDE_GO_TRUSTED_REFERENCE_TARGET_ID`.
  The API requires a read-only receipt from this exact target, with both write
  privileges and no broader role access, in addition to the canonical private
  database/schema and public Go ingress capabilities.
- The Go ingress login needs access only to read its scoped routing projection.
  The existing trusted fleet publication role owns snapshot and generation
  regeneration; the web role must not get these privileges.
- Check the current v2 edge capability and scoped authenticated API receipt.
  Use a disposable project and real receiver to
  verify matching and unmatched, stale and duplicate retries, wrong project,
  retirement and deliberate re-registration, paused source, re-activation,
  quota accounting, and a failed projector without a success response.
- Do not promote the dashboard option until it can observe the real dev Go
  edge readiness and actual dedicated propagation receipts. Admission still
  requires each project's normal independently maintained ownership and plan
  capacity. No project/workspace-specific feature allowlist is needed.

Rollback disables new reference activity: stop reference publication and
front-end capability, pause the impacted reference sources, wait for Go to
acknowledge their pause, and keep bindings and tombstones during rollback.
Do not drop tombstones or downgrade an active reference-mode fleet reader
as a shortcut. Existing v1 configurations remain separate until callers
confirm their migration. These steps do not activate or change production.
