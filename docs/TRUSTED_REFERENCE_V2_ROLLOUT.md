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

- Keep `HOOKSTRIDE_GO_TRUSTED_REFERENCE_ROLLOUT` off while the approved Go
  schema and public runtime, Django API, and fleet config sync are being
  updated. Do not publish a reference-mode snapshot to a mixed-version fleet.
- Use a dedicated non-inherited login for the Django reference client. Grant
  schema usage and execute on the exact
  `publish_trusted_reference_binding(uuid,uuid,uuid,uuid,uuid,uuid,text)`
  and `retire_trusted_reference_binding(uuid,uuid,uuid,uuid,uuid,uuid,text)`
  functions only. Do not grant table access or reuse an owner, config-sync,
  ingress-writer, worker or dashboard credential.
- Configure the API-only DSN with certificate hostname verification and a
  separately pinned `HOOKSTRIDE_GO_TRUSTED_REFERENCE_TARGET_ID`. The
  database validates the active target and workspace/project/source/destination.
- The Go ingress login needs access only to read its scoped routing projection.
  The existing trusted fleet publication role owns snapshot and generation
  regeneration; the web role must not get these privileges.
- Enable the same global readiness setting on the validated dev runtimes. Use
  the current v2 edge status, then a disposable project and real receiver to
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
