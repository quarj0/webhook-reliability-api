# Native source setup rollout

The public provider catalog is metadata, not a setup allowlist. The initial managed rollout covered Checkout.com and Sumsub. Additional
providers qualify only after the control-plane input, delivery receiver
contract, authentication, payload parsing, and signed delivery are covered.
See the commissioned core provider candidate below.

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
sandbox coverage before a provider is promoted. At that initial audit only Checkout.com and Sumsub qualified for managed setup.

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

### Deployment-wide GitBucket development capability

The staging Compose files forward the optional global provider selector
`HOOKSTRIDE_GO_NATIVE_SOURCE_PREVIEW_PROVIDER` to Django API, config-sync,
and Go ingress. The default remains empty until the deployment's native
GitBucket receiver capability is commissioned. No project or workspace
selector can limit provider access. Use `gitbucket` to commission the
verified GitBucket provider for every eligible project in dev at once.
Medusa Cloud remains catalog-only and is not advertised or projected.

Django/config-sync require the canonical HTTPS development ingress origin
(`https://api-dev.hookstride.com`), and Go requires commissioned
`staging-serve-public-ingress`. Existing exact project/environment membership,
source signature, route/destination, and Go authority rules still apply.
Typed predicates additionally require an entitled workspace plan; basic
routing on an enabled provider does not. An edge advertisement alone grants
no access. Testing remains a separately isolated simulation environment.

Verify the effective global selector on all three dev services, exact
serving SHA, distinct disposable databases, approved TLS route and owned
receiver. Verify two independent commissioned projects share the capability
while foreign source/destination and uncommissioned projects remain denied.
Use a real GitBucket push and byte-identical retry to prove a single receipt,
debit and signed delivery. Remove only disposable fixtures after verification.
Local interoperability does not establish actual hosted commissioning.

## Commissioned core provider setup (review candidate)

The Stripe, GitHub and Paystack portion of the older Release 2 retirement
candidate (#859) is forward-ported to the current commissioned v2 receiver.
New setup on an authoritative Production fleet project requires the genuine
Go public ingress advertisement, same-project active destination, appropriate
source/route authorization and existing plan caps. No provider-specific
environment switch or workspace allowlist is added. An older Go receiver
without the advertised provider cannot provision a new managed source.
Existing legacy source identity, credentials, callback and receipt history
are not migrated or relabelled. Retirement of the legacy runtime remains
separate. Stripe can create a paused source to obtain its callback URL before
receiving the provider signing secret; it cannot publish or activate without
that credential and an active route.

The catalog contains 102 metadata entries; one (Braintree) is explicitly
unverified. Catalog verifier implementation and fixture validation do not
imply the corresponding vendor's setup is managed or its callback has been
generated by that vendor. The normal managed native setup set is Checkout.com,
Sumsub, Standard Webhooks, Stripe, GitHub and Paystack; Custom HMAC and Shopify
have separate existing setup contracts. GitBucket is a globally commissioned
dev capability, not a tenant pilot. Medusa Cloud and other unqualified
providers remain outside the managed setup set.

For independent signature generation, run
`bash scripts/rehearse-native-sdk-provider.sh` against a freshly created
disposable loopback `hookstride_data_plane_test` database. It uses the pinned
Stripe, Octokit and Standard Webhooks libraries to generate fresh signed local
events without calling vendor APIs, and separately generates both Paystack
legacy and timestamped-v2 HMAC wire fixtures. All five canonical v2 ingress
cases exercise actual HTTPS, PostgreSQL receipts, scope denial, tampering,
stale or ambiguous authentication, deduplication/collision behavior, typed
routing and transform projection, legacy-compatible receipt confirmation,
exact allowance debit and a verified TLS receiver plus retained evidence.
The packages are npm lockfile-pinned and install scripts are disabled.
These are independent SDK/wire-generated local fixtures, not hosted vendor
callbacks. The real local GitBucket server push remains the separate pinned
`rehearse-gitbucket-provider.sh` verification. External sandbox callback
delivery requires the appropriate vendor test account and remains a later
qualification step.

The catalog fixture regression also challenges every successful provider
fixture with an unrelated credential (using alternate correctly encoded
credentials/public keys for the corresponding verifier where applicable).
For providers whose scheme actually authenticates raw bytes we additionally
challenge the original signature with a one-byte modification, including the
existing local GitBucket and Medusa callbacks. Secret-header, signed-field,
query and canonical-form authentication are not misrepresented as authenticating
every raw body byte; their provider-specific verification and negative
fixtures remain separate. Local measured coverage: all 102 slugs exercised,
101 positive authentication fixtures across 27 scheme families, with Braintree
alone explicitly rejected. All 101 reject an unrelated credential; 82
raw-body-authenticating providers (20 families) additionally reject a byte
modification. These are local protocol fixtures, not vendor account evidence.
