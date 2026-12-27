# Issue #163: local forwarding development verification

Historical verification of `feat/163-local-forwarding`. Current runtime exposes
bounded authenticated preview sessions automatically when encrypted ingress is
available. Go-managed and Shopify sources are not supported by this Django
preview path; no fallback or deployment flag can grant them access. The historical
tests below are synthetic, not evidence of availability on every live receiver.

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
and membership; each short poll checks token/MFA, role, source,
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

Limits: three active sessions/project, short polls serialized per session with
no server-side waiting, five events/batch, a 60-second delivery lease, 256 pending
events/session, 20 offers/event, two-minute idle expiry, and one-hour absolute
expiry. Session operations are throttled at 120/minute/user. Overload stops a
preview explicitly instead of silently evicting events; normal incoming event
accounting/destination scheduling remain unchanged. Preview writes share the
existing acceptance transaction and database, so this is not a separately
isolated infrastructure service. The runtime must retain encrypted ingress and egress requirements, exact source,
project, token and membership scope. A source that moves to Go stops preview
reads; the creator may revoke its existing preview session.

`prune_local_sessions` removes at most 500 expired/revoked/idle sessions per run.
Runtime schedules this bounded cleanup automatically when ingress is ready.
The feature is not a durable historical replay service. At-least-once semantics apply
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
  three-session project cap; simultaneous short polls serialize safely; concurrent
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

## Automatic cleanup and production configuration

Celery Beat schedules local-forwarding cleanup once a minute when ingress is
configured, with the production egress proxy requirement preserved. Runtime
cleanup rechecks the ingress/preview capability. Each run removes up to 500
stopped or expired sessions and their preview entries, skipping rows held by
other transactions on PostgreSQL. The management command remains available
for manual cleanup, including when ingress configuration is unavailable.

Both Compose stacks use the application readiness contract rather than a
manual local-forwarding deployment flag. The authenticated Django preview remains
restricted to supported Django-managed sources; Go-managed sources need a
separate verified runtime implementation.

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

## Follow-up: strict API schema and CI investigation

The original PR-head `api` and backend `test` jobs both failed at
`manage.py spectacular --validate --fail-on-warn`. Their actual logs show
**20 errors, 4 unique**, all missing serializer declarations on the four local
session APIViews. The same failure was reproduced locally before editing.

Added explicit drf-spectacular request/response declarations for all five
operations (create/list/poll/ACK/revoke): the existing input validation bounds,
session metadata and creation limits, nested JSON event envelopes/offer attempts,
empty/bounded batches, Boolean ACK/revoke results, field-validation errors,
access/throttle/conflict responses and stopped-session reasons. ACK/revoke do not
consume request bodies and are documented accordingly. Existing handler/function
ASTs are unchanged except for schema decorators; no permission or delivery logic
was changed. Strict schema generation now completes without diagnostics and no
warning suppression. Four schema regression tests assert generation, security,
UUID parameters, input limits and response/error contracts.

Follow-up verification (Python 3.14.6 backend):

- Full backend suite: **545 passed, 1 failed, 3 skipped, 120 subtests passed**.
  The failure remains the identical pre-existing Google signup-intent source
  assertion described above; no Google-authentication code or test was changed.
- PostgreSQL 17 schema/forwarding/live suite: **35 passed, 10 subtests passed**.
  Includes the real CLI/loopback flow and concurrency/security coverage.
- Full CLI suite: **118 passed**.
- Strict OpenAPI validation, repository-wide Ruff, Django system/deployment
  settings checks, migration drift, both Compose configurations, offline static
  collection (169 files, 489 post-processed), gevent import and the dry-run pilot
  all passed. Local PostgreSQL migration apply → rollback to ingress 0004 →
  reapply 0005 passed.
- Local image verification was attempted with transient BuildKit CA mounts in a
  temporary Dockerfile (repository/deployment files unchanged). It failed before
  application build steps because the managed 7.9 GiB filesystem ran out of
  space while preparing Python base-image snapshots. Task-owned build cache was
  selectively removed to restore workspace capacity. **The Docker-build release
  gate is still open; this is not a successful image-build result.**

Security review evidence is the project/token/source isolation, current
MFA/role/revocation checks, verified-ingress gating, bounded queue/lease/cleanup,
loopback/proxy/redirect/terminal safety and independent usage/destination tests
listed above. This follow-up preserves all those controls. Independent reviewer
sign-off, remote network/edge checks and staging load validation remain required;
this technical verification is not a substitute for independent security review.

The owner identified the intended remote target as `https://api-dev.hookstride.com`
and `backend-dev`, with `https://hookstride-dev.quarjoba.workers.dev` as the dev UI.
Remote staging was **not executed**:

1. `HOOKSTRIDE_CONTROL_TOKEN` is not configured in the execution environment.
   No token value was read, displayed or requested in chat.
2. No Coolify configuration access is attached to verify the running dev service's
   database connection is isolated from production. Public health responses or
   the committed Compose design cannot establish that fact.
3. The inspected `backend-dev` head (`0a455daea70c8a0401af7e634e46a15a8e4125a1`)
   has no local-forwarding implementation or migration. PR #208 has not been
   deployed/promoted to that branch or service, and feature readiness cannot be
   asserted. No branch, feature flag or deployed configuration was changed.
4. Accordingly, real QA project/source UUIDs could not be retrieved, and no
   `Local Forwarding QA` project or `CLI Forwarding Test` source was created.

After isolated DB/configuration evidence, a reviewed dev build containing the
migration/feature, a development-only environment token and cleanup scheduling
are available, retrieve or create those dedicated QA resources via existing
supported APIs, then verify the full signed-event/listener/reconnect/ACK/expiry/
revocation/cleanup flow. Do not reuse production identifiers or send synthetic
events to customer sources/destinations. Historical development verification
is not evidence of current live Go preview support.
