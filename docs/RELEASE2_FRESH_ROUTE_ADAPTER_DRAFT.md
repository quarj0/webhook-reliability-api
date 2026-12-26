# Initial production route adapter — review-only stack

Dependency: same-database reset coordinator in this stacked candidate, main 12680e37. This is a concrete
route component only; it is not wired to a production executable or host.

Under the existing production writer lease, four exact byte models are
allowed: stock legacy route, legacy with highest-priority maintenance
catchall, stock dual-runtime route with the same catchall, and stock final
dual-runtime route. The immutable plan binds all four route SHA256 hashes,
the candidate-pinned maintenance name and exact callback path. Unknown,
altered, noncanonical or third route bytes and lost leases fail closed;
no broad catch-all route beyond the existing API hostname is introduced.
Opening final dual route exactly reproduces ordinary runtime_model so the
current rollout controller can recognize it after fresh transition.

The maintenance service is a fixed credential-free 503 responder with
Retry-After 30 and no-store for every valid HTTP method, including
/billing/webhooks/paystack/. It never reads request bodies or logs paths or
headers; Expect: 100-continue does not accept the body. A bounded responder
uses a short connection timeout and replies retryable 503 under saturation
where the socket remains available. No application/database/provider network
or public port should be attached to the immutable maintenance container.

Actual host adapter must prove the exact private responder image, unique
route binding and public+origin 503 with Retry-After (including exact old
callback path and representative mutations), no alternative public routes,
and writer/DB identity, old drain and candidate health. While all public
traffic is fenced, new private runtime is verified and dual model staged.
The coordinator's exact durable commit is re-synced before public new
opening; rollback-authorized record likewise before public old opening, only
after verified pre-reset backup restoration if reset could have occurred.
Unknown routes/failure leave maintenance, and postcommit only forwards to
new, never automatic old restoration after possible new writes.

The historic Paystack callback path remains fenced through final readiness.
Opening the stock new route requires separately verified isolation: archived
old reference/callback cannot credit a new account, initiate a new charge,
or mutate old DB. Actual provider status and old test classification are
owner evidence; no real payment/refund/cancellation occurs here. If
unresolved, leave maintenance and do not open or silently add an unsupported
permanent route that breaks ordinary controller identification.

The local/hosted fixture uses actual file lease and exact atomic route
transitions in disposable directories and actual loopback HTTP responder
requests, including callback, arbitrary methods, durable authority refusal,
unknown route, callback gate refusal and exact stock final model. It does
not simulate proof of actual Traefik/edge priority, deployed image, DB
credentials, or writer state. Those remain actual host adapter gates.
No existing production route file, traffic, container, credentials,
provider state or database is modified by this PR.
