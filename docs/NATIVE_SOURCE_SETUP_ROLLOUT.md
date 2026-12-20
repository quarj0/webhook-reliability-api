# Native source setup rollout

The public provider catalog is metadata, not a setup allowlist. The first
managed rollout covers Checkout.com and Sumsub. Other entries stay catalog-only
until the control-plane input, delivery receiver contract, authentication,
payload parsing, and signed delivery are covered. Existing source types are
unchanged.

## Project setup contract

- The project must be in Production mode with commissioned Go ingress. Its
  configured public v2 edge must advertise the provider on a managed ingress
  response. An old, missing, or unreachable edge does not qualify.
- Read `native_setup_providers` from the existing project source inventory
  endpoint. Submit the selected provider, a provider webhook secret, and an active
  destination in the same project with event-rule routing. Use the existing
  secret endpoint to replace the provider credential; replies do not reveal it.
- The resulting callback is `<ingest_origin>/ingest/v2/<source_id>/`. Configure
  Checkout.com's signed workflow action or Sumsub's webhook manager with that
  callback and the matching secret. For Sumsub use HMAC-SHA256 or HMAC-SHA512.
- The same project-scoped authority, sealed projection, and tenant routing apply
  as for existing managed sources. A source with no active destination is not
  projected. Catalog visibility does not imply eligibility or permission.

## Release verification

Before claiming hosted support, use disposable dev projects and provider
sandboxes or approved provider test accounts. Set up each source, send a signed
sample from the provider itself, match the received event to Delivery Inspector
and the chosen receiver, and verify no duplicate delivery on retry. Confirm
Testing and an uncommissioned project remain ineligible. Do not use real
customer events or credentials for the rollout check.

## Catalog fixture audit

An initial audit exercised all 100 catalog entries on a disposable Go test database using
the repository's signed or authenticated fixtures plus local fixtures for
missing and documented callback shapes. Each entry reached an HTTPS test
receiver with a verified Hookstride delivery signature and a single delivery
after the same callback was retried. The audit fixed provider event-type
extraction, the Dropbox Sign multipart callback and acknowledgement, and
atomic intake for GoCardless, HubSpot, and Okta event batches.

This evidence covers the receiver pipeline, not live onboarding or provider
sandboxes. The fixture harness uses local source configurations and a fixed
verification time for recorded tests. Several vendor fixtures are synthetic
rather than captured provider callbacks. Batch requests authenticate the whole
request using the existing provider verifier, accept at most 250 GoCardless
events or 100 HubSpot/Okta events, and commit receipts, outbox work, and quota
atomically. Per-vendor setup protocols,
including verification challenges or additional media formats, still need
sandbox coverage before a provider is promoted. The managed setup rollout
allowlist remains Checkout.com and Sumsub.

## Catalog verification exceptions

Braintree remains discoverable, but native authentication is unavailable
in this release. The catalog marks it unverified; Go rejects its verifier
selection rather than accepting legacy digest credentials.

Cloudinary verification requires its documented SHA-256 configuration and
rejects SHA-1 notifications. This does not enable managed Cloudinary setup;
a real provider-generated SHA-256 sandbox callback is still necessary
before enabling provisioning. See [Cloudinary’s notification-signature documentation](https://cloudinary.com/documentation/notification_signatures). Native event type extraction uses the signed JSON field
declared in the provider catalog when there is no specialized extractor.

## GitBucket and Medusa Cloud catalog entries

- [GitBucket 4.46+](https://github.com/gitbucket/gitbucket/blob/master/CHANGELOG.md):
  configure JSON delivery and a webhook secret. The verifier requires the
  SHA-256 signature; it does not fall back to the older SHA-1 header.
  GitBucket event/delivery headers are not signed, so Hookstride currently
  routes verified requests as `gitbucket.event` with body-based retry identity.
- [Medusa Cloud](https://docs.medusajs.com/cloud/webhooks/reference):
  verify the signed JSON envelope, timestamp, and event type for Cloud
  notifications such as deployments. This is not the Medusa Store
  order-event subscriber integration.

The two entries are tested with signed synthetic JSON callbacks and remain
catalog-only for managed setup. Before allowing provisioning, verify an
actual callback from the named provider in a commissioned dev project and
confirm delivery and replay behavior. Do not claim real provider support in
the picker while setup is unavailable.

### Single-project GitBucket and Medusa Cloud development pilot

The prospective managed setup uses the existing encrypted Go projection
and existing same-project destination and role checks. It is unavailable
by default. After explicit sandbox approval, pin a single disposable
commissioned project with `HOOKSTRIDE_GO_NATIVE_SOURCE_PREVIEW_PROJECT`
on the Django control plane/config-sync and the Go ingress. Django requires
its configured ingress origin and the advertised ingress origin to both
be the canonical HTTPS dev API. Go refuses the pilot outside the
`staging-serve-public-ingress` runtime and checks the exact project on
the sealed source. Shared edge discovery does not grant another project
setup rights; its result is filtered for the current project.

Do not configure this pilot on a production host or customer project.
Before advertising customer availability, verify provider-generated
callbacks for each provider using the test project and receiver, including
one stable receipt on retry. The new catalog entries remain discoverable
without enabling any project to create them.

### Manual-secret payment providers: Razorpay and Lemon Squeezy

Razorpay and Lemon Squeezy use the same single-project development pilot as
GitBucket and Medusa Cloud; both remain disabled without an approved
commissioned dev project and a capable v2 edge. This change does not enable
the pilot or add a provider API call, OAuth credential, endpoint challenge,
or publisher side effect.

Use a unique webhook signing secret, not a merchant API credential.
Both vendors let the merchant choose the secret independently of creating
the endpoint, so an eligible Hookstride source can be configured first with
a same-project test receiver. Register its canonical v2 callback URL and
the same secret in the vendor's sandbox/Test settings afterward. See
[Razorpay's webhooks guide](https://razorpay.com/docs/webhooks) and
[Lemon Squeezy's webhook setup](https://docs.lemonsqueezy.com/help/webhooks).

Hookstride reuses the existing raw-body verifiers and classifies Razorpay
events from the authenticated JSON `event` field, and Lemon Squeezy from
`meta.event_name`. Catalog delivery/event header values are not promoted to
trusted retry or routing inputs. Delivery acceptance uses the same receipt,
quota and outbox transaction as the other commissioned sources.

Fixture verification is not sandbox evidence. Before listing either
provider as usable, obtain a real vendor-generated signed Test callback,
confirm its type in Delivery Inspector and the exact test receiver, then
verify a retry produces no duplicate event or quota debit. Reject an
incorrect or revoked secret and prove separate credentials/data/quota for
Hookstride's Testing and Production modes before representing mode parity.
There are no real merchant credentials or callback operations in this change.
