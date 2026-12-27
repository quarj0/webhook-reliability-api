# Custom funded meter — review only

This owner-only SQL primitive follows the separately reviewed paid-period source
and target activation witness. It is deliberately not part of runtime schema
initialization, checkout readiness or any live migration or grant. The hosted
fixture uses the exact real Django and Go schemas on one disposable PostgreSQL
18.7 instance (production same-database model), with synthetic provider payment
and explicit test-only readiness. The actual split-database DEV configuration
is not silently treated as commissioned; it must independently prove a safe
source/target handshake or use an isolated equivalent same-DB QA deployment
before allowing checkout or any purchased grant to become live.

The common credential-verified outbound wrapper must call the primitive in
its existing acceptance transaction after writing the canonical receipt, event
and HTTP outbox. A server-generated internal scope/key tied to the event UUID
covers a submission without a client idempotency key, retaining existing
no-client-key new-submission semantics. Ordinary outbound and fan-out can debit
once per actual accepted destination; duplicates return the original receipt and
billing measurement. Every new debit is checked against the exact live paid
period, immutable source/target witness, current scoped project/roster, source
revocation/seal and fresh target authority. No calendar grant is copied or
charged. Payload remains outside the meter; the acceptance wrapper supplies
verified original uncompressed UTF-8 byte length, not client-controlled units.
The receipt binds the funded event, source period, units, retention and delivery
capacity. An accepted receipt and source period survive expiry or source stop;
ordinary funded delivery must continue without a second charge.

Pending work before readiness can become true: common actual restricted Go
outbound wrapper, ingress and polling accepted event/notification scope,
manual replay vs same-ID retries, hold admission and promotion/release with
immutable original terms, automatic paid publisher/renewal of bounded target
authority and seal/reconcile (source revocation must immediately refuse new
debits), worker rate enforcement across the workspace with exact active lease,
per-event purchased retention on HTTP and polling cleanup, ledger compaction
and closed-grant/erasure witness. Existing public/default routes and commercial
policy are untouched. This source alone grants no customer authority.
