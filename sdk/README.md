# Hookstride SDKs

Use a server-side SDK to submit an event from your application or verify a signed request at a receiving endpoint. The Python CLI is a separate tool used from a terminal.

## Language support

Python, Go, PHP, Java, Rust, C++ and Ruby have independent package and release checks. The Node.js SDK supports both plain JavaScript and TypeScript. For browser JavaScript, use the [same-origin example](examples/browser-js/README.md) and keep the delivery key on your backend.

Each SDK must pass its own package/import and protocol checks before it is listed as released. This directory is not an npm, PyPI, Packagist, Maven Central, Go module, crates.io, RubyGems, or C++ registry release announcement.

## SDK license

The eight language SDKs are licensed under MIT, as stated in their individual `LICENSE` files. This does not license the Hookstride application, the CLI, or any other part of the repository.

## Delivery contract

- Send an event with `POST /api/v1/events/`, a project delivery key, and a stable idempotency key. A returned event ID is acceptance, not proof that the receiver got the event.
- For signed delivery verification, keep the original body bytes. The digest is HMAC-SHA-256 over the ASCII timestamp, a literal period, and those original bytes. Follow the documented timestamp window and constant-time comparison.
- Do not reconstruct JSON before checking the signature. Only the standard signed envelope binds its ID to the authenticated body; don't assume an unsigned header is authenticated for an original or mapped JSON payload.

[Hookstride developer documentation](https://hookstride.com/docs)
