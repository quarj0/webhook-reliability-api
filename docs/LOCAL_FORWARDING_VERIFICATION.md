# Issue #163: local forwarding development verification

Status: implemented on `feat/163-local-forwarding`, **unreleased and disabled by
default**. No deployment, branch promotion, CLI publication, pricing/billing,
Cloudflare configuration, dashboard or authentication-flow changes are included.

## Architecture and security review notes

The existing CLI uses Typer, httpx and its in-memory console token scope. The
existing Control API authenticates management tokens and enforces active account,
project and membership access; source mutation requires developer access. The
existing ingress verifies raw provider signatures, parses the payload, enforces
unique receipts, meters acceptance and resolves project-owned destinations in
one transaction. None of those authentication or delivery implementations is
replaced.

The new session explicitly subscribes to one source already owned by the selected
project. This subscription authorizes the developer's preview independently of
production destination rules/reference bindings. It never trusts event metadata
to choose another project, never creates a destination, and does not bypass the
normal ingress signature, routing, quota, replay-receipt or transaction checks.
A preview of a source deliberately includes its newly accepted events even when
no production destination matches. Use a separate development project/source
when its payloads should not be copied to a developer's machine.

Two ingress-owned tables hold temporary session metadata and per-session incoming
message references/leases/acknowledgments. The queue does not duplicate payloads
or contain new bearer secrets. Its insertion point is after successful verified
new-message ingestion and routing, inside the existing acceptance transaction.
No history query, duplicate acceptance, redispatch path, public schema, production
retry scheduler or extra usage charge is introduced. Existing destinations and
local preview receive independent delivery state.

Sessions are bound to the creating Control token, source and project. Other users
or tokens cannot poll/ACK/revoke them. Every request checks current token state
and membership; every long-poll iteration checks token/MFA, role, source,
project/account, expiry and revocation again. Data already handed to an authorized
client cannot be recalled on revocation. The client checks known expiry before
each local POST. A hard-killed CLI may resume the same active session using the
same token before idle expiry; tokens and payloads are never written locally.

Receiver URLs are constructed from an integer port and a restricted path using
numeric `127.0.0.1`; no DNS lookup or caller-selected remote URL is involved.
Receiver requests ignore proxy environment settings, use five-second timeouts,
and follow no redirects. API requests retain normal HTTPS verification, have a
25-second client timeout and a 400 KiB response cap. Local envelopes are capped
at 64 KiB. Provider signatures and authentication headers are never forwarded;
local-only headers are NOT production authentication. Untrusted event types,
payloads, receiver bodies, transport exceptions and secrets are not displayed.
Existing console escaping protects source-list names and other selected fields.

Limits: three active sessions/project, one active poll/session, a maximum
15-second long poll, five events/batch, a 60-second delivery lease, 256 pending
events/session, 20 offers/event, two-minute idle expiry, and one-hour absolute
expiry. Session operations are throttled at 120/minute/user. Overload stops a
preview explicitly instead of silently evicting events; normal incoming event
accounting/destination scheduling remain unchanged. Preview writes share the
existing acceptance transaction and database, so this is not a separately
isolated infrastructure service. Deploy/load-test with the feature disabled
initially; enable only for the reviewed development environment.

`prune_local_sessions` removes at most 500 expired/revoked/idle sessions per run.
An operator must arrange regular execution before enabling the feature. The
feature is not a durable historical replay service. At-least-once semantics apply
only within the session lifetime and documented resource limits. Receivers must
atomically deduplicate the stable incoming message UUID before side effects.

## Tests performed in the managed development workspace

All incoming events and receiver traffic used newly created local test data.
No production/customer source or destination received synthetic traffic.

- Backend interpreter: **Python 3.14.6**; CLI interpreter: **Python 3.14.8**.
- `uv lock --check --offline` and the same command with `--project cli`: passed;
  both committed lockfiles are unchanged. `uv pip check` for both environments:
  passed. No new runtime dependencies.
- `python manage.py check`: passed, no issues.
- `python manage.py makemigrations --check --dry-run`: passed, no drift.
- Ruff over all changed backend/CLI Python files: passed. `git diff --check`:
  passed.
- Complete CLI suite: **118 passed**. Covers existing commands, console behavior,
  receiver success/500/timeout/redirects, malformed/oversized responses,
  sanitization, resume, connection loss and dropped ACK responses.
- PostgreSQL 17 feature suite (`tests/test_local_forwarding.py` and
  `tests/test_local_forwarding_live.py`): **31 passed, 5 subtests passed**.
  Includes cross-tenant/token/source denial, token/MFA/role/project revocation,
  expiry, invalid signatures, history exclusion, provider replay, isolated
  acknowledgments, lease/redelivery, retry/backlog/payload caps, unchanged
  destination scheduling and metering, cleanup, and rate limits.
- PostgreSQL concurrency tests: simultaneous session creation preserves the
  three-session project cap; simultaneous long polls return 200/409; concurrent
  verified bursts reach two independent session queues without losing metering.
- Real development end-to-end test: Django LiveServer + signed custom ingress +
  an actual CLI subprocess + `127.0.0.1` HTTP receiver. Confirmed envelope and
  headers, HTTP 204 acknowledgment, no token/provider signature at the receiver,
  no payload/token in console output, and Ctrl+C session revocation. Passed.
  This test skips when CLI development dependencies are not installed; the three
  row-lock tests skip outside PostgreSQL.
- Complete backend suite (SQLite): **541 passed, 1 failed, 3 skipped,
  115 subtests passed**. The failure is
  `NextGoogleLoginTests.test_nextjs_google_signup_intent_is_preserved`, which
  looks for `googleLoginUrl + "?intent=signup"` in the wrapper `page.tsx` after
  the existing UI split. The identical test fails on an untouched detached
  checkout of base `d8fa355` (**1 failed**). No authentication/frontend code or
  that unrelated test was changed to hide the existing failure.

## Remaining manual release gates

- **No Coolify staging credentials or external development token were attached**,
  so remote Coolify-to-developer-network forwarding is not verified. Repeat the
  flow on a dedicated staging source/project with its own credentials, no
  production/customer routes. Check proxy timeouts, Control API access, TTL,
  revocation, backlog reporting, reconnect after disconnect, and receiver
  idempotency on a deliberately lost ACK.
- Have the implementation and migration reviewed, including PostgreSQL concurrency
  behavior, shared-database load at limits, cleanup scheduling, and privacy of
  development payloads. Existing broader ingress security/release gates still
  apply; no public inbound rollout is authorized by these local tests.
- A production Docker build and staging egress/WAF review were not performed as
  part of this local forwarding verification. Neither feature enablement nor a
  CLI release should be advertised based solely on this PR.
- Do not merge or publish until review/verification gates are satisfied. The
  existing Google-login baseline test failure should be resolved separately by
  its owner; the full repository suite is not entirely green.
