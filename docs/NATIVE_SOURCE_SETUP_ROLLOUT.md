# Native source setup

## Shared provider availability

All projects use the same verified provider registry. The dashboard lists the entire
catalog, including Braintree, which has no supported verifier. Go advertises
verified native providers and handles Shopify and Custom HMAC separately.
Django checks the edge response, project ownership, environment, source allowance
and destination before accepting setup. Testing remains a local simulation.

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
