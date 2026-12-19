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
