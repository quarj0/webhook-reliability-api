# Isolated same-database billing QA topology

The existing development backend and Go fleet use separate PostgreSQL databases. The new paid period and legacy escrow transitions intentionally require one actual database transaction; sharing a server hostname or copying a credential is not proof of that requirement. Do not repoint the current DEV or production stack.

This review-only Compose schema proof creates a **fresh, local internal-network PostgreSQL 18.7** with no persistent data, published port, external network or live provider credentials. It builds the actual Django and Go images, applies their normal source and target schema initializers to the same database, and checks both schemas and untouched paid authority. The synthetic owner credential is for schema proof only and must never be used as an API runtime login. No web service, worker, checkout, Paystack request or activation is started. The GitHub-hosted job removes only its own uniquely named disposable stack.

## Later isolated dev-site acceptance

After the actual restricted billing runtime, metering, held/manual replay, inbound/polling, dispatch-rate and retention enforcement, refund/expiry and exact payment policy are reviewed and passing:

1. Provision a distinct owner-approved QA resource with one PostgreSQL database, separately scoped owner/migration and least-privilege Django/Go runtime roles, Redis, test-only synthetic accounts and receiver, private worker network, and a dedicated HTTPS test host. Validate source and target IDs, schema/role grants, pinned runtime manifest and current issuer; no existing DEV or production credentials/data/volumes are copied.
2. Use a scoped isolated provider sandbox (or deterministic local mock first), explicit approved currency/tax/FX terms, and verify the complete quote → consent → payment → paid-pending → committed target/paid clock → actual event debit → retry/hold/replay/refund/expiry path. Never commission paid readiness from a schema proof.
3. Point the existing dev frontend to the QA backend through an explicitly approved isolated preview/test integration, not by modifying the production site's API or silently replacing the shared DEV database. Verify every dashboard billing and event path with synthetic accounts, then remove the isolated test resource when approved.

A split-database deployment remains fail-closed until an independently designed and tested durable cross-database authority handoff preserves the same no-double-debit/no-paid-clock-before-target invariant. No distributed transaction or live topology change is implied by this source.

## Full dormant schema composition fixture

The actual same-database PostgreSQL test installs every reviewed current target authority SQL file in one transaction in a disposable GitHub-hosted database. It verifies the full rollback inventory and absence of any operational pin/paid source/grant. Its schema digest is not a deployment or runtime approval. The separate Compose topology proof remains non-activating; no owner-dev website is wired to it until all provider/routing/session/readiness/payment gates are complete.


## Reviewed owner-local contract and readiness commands

On the exact reviewed checkout, the following command **only renders** the
canonical ordered source hashes, runtime manifest and 19 distinct database
role interface requirements; it does not connect to PostgreSQL, execute SQL,
generate credentials, grant anything or contact a payment provider.

```sh
python manage.py render_versioned_billing_qa_contract
```

Use an independently approved isolated QA database name beginning with
`hookstride_billing_qa`. Once the owner has separately authorized and
commissioned that actual isolated environment, the following is a read-only
scope check against its exact named database, synthetic workspace, target UUID,
and source manifest. It refuses other database names and mismatched physical
pins. It reports missing evidence rather than activating anything.

```sh
python manage.py inspect_versioned_billing_qa_readiness \
  --database-name <exact-isolated-database> \
  --workspace <synthetic-workspace-uuid> \
  --target <commissioned-target-uuid> \
  --runtime-manifest <exact-generated-digest>
```

The role list describes required versioned execute interfaces. It is not a
grant script: the separate base/API compatibility connection and delivery
worker must retain their individually reviewed pre-existing restricted
capabilities. Every connection must use the exact pinned physical database,
TLS verify-full, distinct scoped login and actual service observations. The
manifest is not an installation receipt. The full isolated fixture checks
these interfaces and the independent hold-notice, private control wire and
client-mTLS edge wire evidence before payment readiness.

The disposable full same-database PostgreSQL/Go HTTPS harness proves
owner-approved synthetic FX and provider receipts, with no external provider
calls: Free bootstrap; $5 Flex25k, $35 Team250k, and Custom3M / 15 projects /
120 days / 100 deliveries per second ($212.50), exact quote consent,
wrong-mode refusal, one payment intent, pending-before-activation, actual
target publication, a real HTTPS receipt and duplicate, exact usage/balance,
paid clock and credit rollover. The current review also exercises actual
refund reconciliation and residual Flex without silently restoring a legacy
allowance. This is not an actual Paystack sandbox receipt from the owner's
account. Before an isolated dev-site checkout, the owner must separately
approve the exact integration/FX/tax policy and verify a previously paid
disposable test transaction with the existing
`verify_versioned_payment_sandbox` command. That action cannot enable a
live integration or charge a customer.

## Source provider compatibility and ordinary TLS boundary

The current source registry has 102 entries. The reviewed new meter supports
81 raw-body-bound or explicitly handled batch provider contracts, not all
catalog entries. The owner-only database guard prevents a new active
incompatible source, source routing change or project reactivation from
stranding an already metered workspace. Never-versioned legacy sources and
paused source setup are unchanged; there is no source-count quota.

Remaining contracts are not claimed to be metered-ready:

* Braintree is catalog-only/unverified.
* Header/credential-only registry schemes: Chargebee, Flutterwave, Cloudflare,
  Datadog, DigitalOcean, GitLab (legacy token), Freshdesk, Postmark, Telegram,
  Auth0, Okta, Contentful (legacy header), and Salesforce.
* Different/partial body binding: Mercado Pago manifest, PayPal CRC32-based
  verification, Mailgun timestamp/token, Twilio canonical form, Figma passcode,
  Dropbox Sign event hash, and Monday JWT. Their existing legacy handling is
  not permission to bill arbitrary unsigned raw bytes.

Telegram's official Bot API documents an HTTPS secret-token header and unique
`update_id`:
https://core.telegram.org/bots/api#setwebhook .
Chargebee documents HTTPS Basic authentication and a unique event identifier:
https://www.chargebee.com/docs/billing/2.0/site-configuration/webhook_settings .
Their bearer authentication is not a body signature. The ordinary Go
HTTP listener currently receives traffic after TLS termination. A trusted
direct TLS connection or a separately reviewed origin-attested method/path/
source/raw-body hash and freshness proof is necessary before these bearer
contracts can be metered. Never trust a caller-provided forwarded-protocol
header. Auth0's official log stream supports several body formats and an
Authorization token, so an exact log-event/batch identity contract is separate:
https://auth0.com/docs/customize/log-streams/custom-log-streams .

Modern GitLab signing tokens use the Standard Webhooks protocol
(https://docs.gitlab.com/user/project/integrations/webhooks/); customers can
use the existing verified Standard Webhooks source rather than reinterpreting
the legacy GitLab secret token. Modern Contentful request verification
(https://www.contentful.com/developers/docs/extensibility/webhooks/request-verification/)
has distinct signed method/path/header/body semantics and needs its own exact
provider credential profile. Existing header-only source credentials are not
silently upgraded or relabeled. Complete actual provider and edge proof is a
release prerequisite for claiming those native shapes compatible.


### Review-only bearer edge wire proof core

The separate synthetic Go test proves actual HTTPS termination at a local edge,
forwarding the exact unmodified body to a local HTTP origin. The origin proof
is purpose-separated HMAC-SHA256 over a canonical allowlisted external host,
POST, exact source UUID/path, random v4 nonce, bounded timestamp, raw SHA256,
provider, a separately domain-bound keyed digest of the original exact
provider credential header, and the exact commissioned edge-profile digest. The origin independently verifies the actual
configured source credential and strict provider event identity. Duplicated
headers, alternate host/path, forged forwarded HTTPS, changed credentials,
tampered body, expired/future proof and ambiguous JSON fail closed.

This core is **not installed as an ordinary receiver route** and does not
alter the metered-provider catalog or enable a source. The eventual restricted
acceptance transaction must bind the fresh edge nonce and proof digest to the
exact source/project/workspace and canonical provider receipt, so identical
provider retry is idempotent and a nonce cannot be reused for another receipt.
The independent actual ordinary edge/origin commissioning receipt, actual
runtime key mount and reviewed restricted meter integration are still
required. Never treat this synthetic test as a live edge or billing receipt.


## Dashboard balance read contract

The ordinary authenticated `GET /control/v2/projects/{project_id}/allowance/`
keeps the current schema-1 response for a never-versioned workspace, including
the existing restricted Go usage observation. Pending paid checkout alone does
not change that contract.

An activated versioned source history selects `allowance.schema_version=2`
and the exact nested `versioned_balance` receipt. This path never calls the
legacy observer. It reads the separate immutable lot/period policies under the
same workspace advisory and source account lock as billing writes, rechecks the
selected project's active membership, and records an actual database observation
time when the exact balance is available. A missing or busy verifier produces
HTTP 503 with a schema-2 unavailable receipt, never another plan or zero credit.
Legacy arithmetic fields are null: do not sum grandfathered `event-v1` credits
with `payload-64kib-v1` units. The actual purchased bands have separate
`allocated`, `consumed`, `remaining`, `policy`, period dates and rollover terms.

The owner billing overview reports the same versioned receipt, keeps authorized
project payment history, and does not present legacy offers or renewal
configuration as the current purchased terms. The interim legacy Team downgrade
and renewal DELETE are refused once versioned history exists. The future
dashboard needs the explicit schema-2 contract before any live versioned
commissioning; schema-1 customers and the existing DEV QA are unchanged.


### Dormant exact bearer receipt and nonce proof

The review-only atomic schema now also installs private origin and edge-nonce
witness tables. The owner-only primitive requires a canonical inbound receipt
created in the current top-level transaction for a first proof, exact current
source/project/workspace and encrypted configuration, original raw-byte digest,
bounded provider-specific identity, and a fresh version-4 nonce. Its first
origin and nonce must commit together. Historical retries can attach only a
new nonce to an already-bound identical receipt; an unbound legacy receipt
cannot be relabeled. Nonces are immutable for at least 24 hours, and the
bounded owner-only cleanup cannot erase a recent replay fence.

A distinct restricted proof login is independently pinned to the same actual
TLS PostgreSQL database, target/manifest, host and edge-profile digest. The review-only signed proof v2 binds this
profile explicitly even if two profiles accidentally share a key. The profile
must ultimately derive from separately verified target/manifest/host/key
identity; a configured digest alone is not commissioning evidence. The first
origin and each nonce retain exact initial/current runtime manifest and edge
profile provenance. It has
no table, sequence, delegation or general acceptance access. The synthetic
full-schema fixture creates an inert never-versioned source and a canonical
receipt origin in a disposable owner transaction, then passes real local HTTPS
edge HMAC proof through the restricted PostgreSQL function. Reusing that proof
fails; a fresh provider retry can bind the same receipt without another debit.
No raw provider credential or payload is stored in the nonce witness.

This **does not yet implement ordinary bearer event admission**. The future
dedicated acceptance wrapper must create the actual receipt/event/queue/hold
and its metering proof, call the private bind in that same transaction, and
rollback everything if the nonce fails. The separate actual edge signer,
runtime login/authority lease, source shape compatibility and restricted
admission routing remain review/commissioning prerequisites; Telegram and
Chargebee are still excluded from the normal metered-provider roster. No live
role, endpoint, grant, charge, edge configuration or provider call is added.
