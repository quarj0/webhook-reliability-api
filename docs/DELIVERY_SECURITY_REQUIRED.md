# Required delivery security policy

Both the public-destination (SSRF/private-network) policy and the diagnostic
header/secret redaction policy are mandatory for every plan. There is no
customer setting, create/update/delete action or feature switch that can
weaken either policy. Existing public HTTPS and supported legacy public
ports are unchanged; private polling/leases do not make outbound receiver
connections and do not use these HTTP delivery settings.

Authenticated Production project viewers can read
`GET /control/v2/projects/{project_id}/delivery-security/` only for their
own active project and current membership. It returns policy version,
both required policy labels, and either `not_attested` with null timestamp
or a narrowly verified recent-worker receipt. The receipt must match the
current Production project and handoff, be at most fifteen minutes old,
contain only the exact fixed fields, arrive over the canonical private v2
route with its implementation marker (never a legacy fallback), and survive
fresh original-bearer authentication, membership/account and handoff checks
after the private network read. A missing/malformed/stale or
unavailable receipt is never represented as enforcement evidence. The
controller does not expose any internal address, credentials, headers or
claim details through this endpoint. Development's canonical private observation route may return the exact
current scoped receipt; the current production runtime lacks that route
and returns `not_attested` rather than claiming a fleet audit.

The Django registration validator rejects all mixed/private/special-use
DNS answers and literal/local/ambiguous addresses. The mandatory fixed
filtering proxy independently resolves the actual destination on delivery;
a previously public registration answer grants no direct egress. Both
Django and Go refuse absent/misconfigured proxy, no environment-proxy or
redirect fallback. Go transport connects only to the immutable configured
proxy address; direct loopback transport exists exclusively in test files.
The existing isolated production proxy image fixture checks a real
DNS-resolved private receiver is denied. No host networking has been
changed by this candidate.

Diagnostic header values are presence-redacted unless they match the
bounded protocol metadata grammar (media type, numeric length/timing,
UUID, Retry-After). Known credential/sensitive header families and
credential-shaped keys/values are redacted before persistence/read/export;
private network literal/hostname text and URL authority, query and
opaque path segments cannot appear as diagnostic evidence. Original
authorized event delivery payload contracts and request signatures are
unchanged. The policy is not a claim to infer every arbitrary secret in
customer-provided data.

A separately reviewed restricted Go receipt schema, writer attestation and
execute-only project-scoped read adapter are still required before this
policy view can report actual recent-worker observations on the current
production runtime. No direct table grants, readiness inventory changes,
route activation, customer settings, billing or frontend changes are made
in this policy/enforcement source candidate.
