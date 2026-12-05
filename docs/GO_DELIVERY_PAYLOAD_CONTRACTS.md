# Go destination delivery contracts (development pilot)

Django authorizes project owners and developers and stores destination configuration. Go renders the preview and the signed delivery through the same bounded renderer. This contract applies to both outbound Go events and events routed by Go inbound. The existing private-source allowlist/rename transform is a different contract.

- Formats: standard signed envelope, raw JSON, and declarative mapped JSON with nested output, scalar constants, event metadata and null for a missing path.
- Receiver auth: signed-only, bearer, or X-Api-Key, with the signature over the actual body. The credential stays encrypted in destination configuration and is never put in a job snapshot or preview response. Go does not follow delivery redirects.
- The first delivery lease pins payload format, field map and authentication mode; credentials can rotate without changing their mode. Retries use the pinned contract. Previously attempted legacy events retain the legacy Go envelope.
- Only an authenticated dashboard project can preview. The private Go route uses the existing project-scoped dashboard read credential and has no public `/go` alias. It does not enqueue, use quota, contact a destination, or change settings.

## Activation gate

`HOOKSTRIDE_GO_PAYLOAD_CONTRACTS_ENABLED` defaults to `0`. Do not enable it in production. First initialize the Go database schema with the upgraded image, then deploy exact reviewed Go API and worker revisions. Set the dashboard project ID to the designated synthetic Go pilot, use a private dashboard origin, and verify that its scoped dashboard credential is reconciled. Enable `WEBHOOK_INGRESS_ENABLED` and `HOOKSTRIDE_GO_PAYLOAD_CONTRACTS_ENABLED=1` only for the intended Django/Go staging and config-sync services.

Explicitly configured destinations use a distinct v2 authentication context, including saved default envelopes. Destinations without a saved contract keep v1 and continue using the legacy envelope. A legacy worker cannot decrypt v2, so deploying it over active v2 configs defers the explicitly configured destinations instead of sending the wrong body. To turn off new use, turn off the Django API feature first and keep the reviewed worker and v2 config synchronization available until jobs that use the contract have drained. Do not downgrade workers while v2 project jobs are pending.

Before calling the feature ready, create a synthetic destination, compare all three preview formats to actual signed receiver bodies (using the recorded sample event ID and time when comparing metadata), then verify private preview auth, no quota debit, a retry after a map change, and tested non-Go/legacy and cross-project behavior.
