# Native dashboard delivery tests (dev)

Production mode in the dev dashboard sends a real event to the selected active
HTTP destination. A test follows normal Go admission, allowance, outbox,
receiver signing, retry and Inspector behavior. Delivery acceptance is not a
receiver acknowledgement. Managed Testing stays persisted and simulated; these
routes cannot reach a Testing project or a polling destination.

The existing externally scoped project API remains unchanged. Native Studio and
Quick Test accept authenticated dashboard sessions with a developer, admin or
owner membership for the same active project. A management token or a project
API key is not a dashboard session. Quick Test sends the fixed setup event;
Studio sends the approved event type and JSON. Both preserve their original
destination-scoped idempotency receipt namespaces. The older keyed Quick
compatibility caller explicitly submits to the canonical Go v2 event endpoint.
A previously accepted v1 request still resolves to the same receipt in v2 and
native Quick; uncertain results are never re-submitted to a legacy route.

## Private service trust and verification

Django derives a dedicated Ed25519 key using HKDF-SHA256 with a Studio-specific
domain and the existing deployment secret. Django migrations publish only the
32-byte public key. The migration service and API must share their deployment
secret. Run migrations during secret rotation before restarting the API.

The pinned fleet sync copies the public verifier to the private Go database
on each refresh. Verification expires after five minutes without refresh.
Go reads the current key on each command and rejects missing or expired trust.
No Studio-specific environment variables or customer credentials are used.

The internal listener uses port 8092 and Django connects to
`http://hookstride-go-dashboard:8092` on the private dashboard network.
Never publish the listener as a host port or route it through Traefik.

Each command checks the current generation and active project, workspace,
destination, handoff, grant expiry and, for dispatch, the signed event type,
exact raw JSON digest and request identity. The Go writer rechecks the same
scope/current generation with locks before inserting the canonical event,
durable receipt and real allowance debit. Capability is a read-only test of
that contract, never a synthetic event.

Before enabling the consumer UI, use an authorized disposable dev project:
verify that the two control/v2 readiness views report dashboard-session
authority for the exact active HTTP destination, that public ingress rejects
the private paths, and that a signed live event and a deliberate retry of the
same UUID yield one acceptance and one allowance debit. Inspect the signed
receiver attempt and retry outcome. Do not use a customer or production
receiver. When authority or signing settings disappear, the session UI must
stop dispatching rather than switching to a project key or another route.
