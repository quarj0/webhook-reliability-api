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

Django owns the **dedicated** Ed25519 signing seed and active key ID
(`HOOKSTRIDE_GO_STUDIO_SIGNING_SEED` and `HOOKSTRIDE_GO_STUDIO_SIGNING_KEY_ID`).
Store the seed only on the Django API, never in Git, the browser, the platform
log, or the Go process. Go receives only public verification keys in
`HOOKSTRIDE_GO_STUDIO_VERIFICATION_KEYS` (a mapping of approved key IDs to raw
32-byte Ed25519 public keys, encoded as unpadded base64url). A change of key uses
an explicit bounded overlap: load both verification keys on Go, then switch the
Django key ID and seed, verify dev capability, and remove the retired public
key. Do not reuse a replay, history or project credential.

The staging manifests set the internal listener to port 8092 and its Django
origin to `http://hookstride-go-dashboard:8092` automatically. That port is
neither host-published nor a Traefik service. The public Go listener on 8088
never mounts these paths. Django communicates on the existing private
dashboard network. No operator or customer toggle selects availability:
the presence of valid private service trust and the existing exact project
authority determine readiness. Missing or malformed keys fail closed for
Studio without interrupting ordinary delivery. No workspace allowlist or
plan override exists.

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
