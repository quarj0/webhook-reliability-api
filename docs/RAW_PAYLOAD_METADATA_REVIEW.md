# Raw payload metadata (dormant review only)

The common Go metadata sidecar measures byte counts before canonicalization and
transforms, keyed to each normalized outbound destination or distinct inbound
notification. It retains no additional payload content. Public request schemas,
canonical idempotency fingerprints, source verification headers, existing
canonical-size acceptance, legacy paid/free terms, SQL debit/receipt/outbox,
and existing delivery behavior are unchanged. No active meter, price, grant,
schema or billing activation is introduced.

* Outbound original JSON value bytes before canonicalization, including normal
  fan-out, actual mTLS route, generated destination tests and authenticated
  Studio command JSON accepted by Go. Distinguish server-generated replay bytes
  from an original historic wire representation; never invent the latter.
* Original accepted inbound JSON and each distinct provider batch raw record
  before transform or routing fan-out. Form original wire bytes and extracted
  Dropbox multipart callback JSON are separately typed; outer unsigned wrapper
  length is measured only as observational metadata and never a payable count.
  A future provider-specific authority policy must validate the exact authenticated
  content and prevent billing malleable representations. A verifier-scheme allowlist
  classifies known strong raw-body cryptographic bindings. Unknown, header-only,
  partial-field, canonical form and CRC32 schemes (including PayPal) do not
  provide proposed units here. Direct Dropbox JSON uses the same nonpayable
  event-hash provenance as extracted multipart callback JSON.
* 64KiB arithmetic max 4 at 256KiB, unknown/unsupported origin or over-limit
  original raw returns no proposed units. The raw-size helper does not reject
  grandfathered legacy acceptance where the existing canonical-size bound still
  allows the request. The helper is not authority; no invoice or debit consumes it.
* Optimized single and grouped SQL currently do not persist this metadata.
  All new paid-model routing must explicitly pass an independently verified
  size/policy with the scoped receipt in its same database transaction; no legacy
  fallback, invented old byte count or double debit on retry. Hold-release,
  inbound batch/mTLS, manual replay, paid retention/rate and restricted role
  tests are required before actual billing can be enabled.

Dedicated hosted tests cover boundaries, original noncanonical outbound
payload sizes and canonical fingerprints, signed inbound JSON and form
conversion, distinct batch records, actual TLS mTLS and multipart callback
without charging wrapper bytes.
