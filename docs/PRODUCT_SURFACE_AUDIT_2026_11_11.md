# Product surface audit — 2026-11-11

Customer onboarding and purchasing are working by operator confirmation. The
latest changes below target development; they are not a production deployment
or public-inbound approval.

## Original criticisms and added requirements

| Area | Current result | Remaining limit |
| --- | --- | --- |
| Basic delivery reliability | Signed live delivery, retry, deduplication and quota reconciliation passed; strict encrypted destination keys verified on staging | Longer representative capacity runs and elapsed uptime history are still needed |
| Routing, filtering and fan-out | Native Stripe, GitHub, Paystack/custom signatures; event patterns, exact-match filters, trusted references and bounded multi-route fan-out | Optional incoming gateway remains gated; core outgoing submission targets one destination |
| Transformations | Envelope/raw JSON and bounded field mapping | No arbitrary transformation scripts or full programmable event pipelines |
| Observability | Queue health, interrupted work, recovered/terminal results, redacted attempts, duration, HTTP guidance, filters, replay and bounded exports | This is not enterprise distributed tracing or a capacity/uptime SLA |
| Currency | Ghana GHS, euro-area EUR, elsewhere/unknown USD; manual choice, dated estimates and exact GHS settlement disclosure | Card conversion/fees depend on the bank; payment history keeps recorded currency |
| Dashboard/mobile | Live refresh, narrow layouts and long-name wrapping checked; stale activity now receives an explicit warning | Production needs the tested frontend promotion |
| CLI | Published 0.3.1 supports core management and inspection. Development 0.3.2 adds queue metrics, pipeline check, JSON exports and confirmed action access | A validated package release and compatible deployed backend are required before advertising new commands |
| Support | Confirmed customer actions, exact allowance/credit facts, masked key metadata and owner-only payment history | Billing/key mutation, MFA and ownership transfer stay in protected flows |
| Cloud-only product | Hosted service remains the offered product | No customer self-hosting offering has been added |
| Maturity/community/integrations | Existing API, CLI, dashboard and four native signature formats are documented accurately | Adoption, ecosystem size and operational history cannot be established by a code change |

## Recommended Support permissions implemented

Support can prepare and confirm project creation/name/slug changes, destination
and incoming source/route operations, reference registration, payload formatting,
signed synthetic tests, eligible event replay, project failure-alert preferences
and tests, and permitted workspace invitations/member role/removal changes.
Only the signed-in user's existing roles apply; confirmation repeats the checks.
The first project can be created with a workspace-scoped approval.

Billing is read-only: current effective allowance, monthly accepted events,
remaining units or active Flex credits, plan status and permitted recorded
payments. Expired Team access uses the same fallback allowance as intake;
inactive Flex access does not advertise usable credits. Reading these facts
never contacts the payment provider or changes a purchase, plan or credit balance.

Keys are metadata-only in Support. Approved test/replay operations use existing
stored destination credentials through the normal delivery worker. No raw key,
provider secret or MFA code is supplied to the model or conversation history.
New-resource one-time secrets stay in the existing private setup modal.
Ownership transfer, MFA/recovery and credential lifecycle changes retain their
protected verification flows. Customer Support cannot operate platform hosting,
global monitoring, or another tenant's resources.

Previews do not dispatch events, email invitations/alerts, or consume quota.
Confirmation uses a five-minute, single-use approval bound to user, scope,
action and payload digest. Normal test/replay usage still consumes event units.
The action registry has no billing or credential-management operations.
Outgoing actions no longer depend on enabling the optional incoming gateway.

## Surface observations

Read-only production and dev checks returned 200 for `/status`, current status
and `/support`; both current status responses were operational. Both history
endpoints reported `available: false`. Dev intentionally does not show the
production monitor's history. Production's monitor-report binding is prepared
in the development configuration and still needs production promotion.

Live browser checks found no page errors. Production's old header overflowed
by about seven pixels at 768px; the corresponding dev pages fit at 320, 390,
768 and 1440px. The fix already exists in dev and needs promotion. Do not
report production mobile polish or historical status integration as completed
until the promoted deployment is checked.

## Validation

- Python 3.14.6, PostgreSQL: 630 tests and 195 subtests passed.
- Support subset: 102 tests and 87 subtests passed, including tenant/role/MFA
  boundaries, stale/reused approvals, quota failures and forbidden operations.
- CLI validation covers metrics, explicit confirmation/cancellation, fixed API
  targets, project/workspace scoping, non-finite/oversized JSON rejection,
  truncation reporting and private console history. Current totals are in CI.
- Real Next.js → Django → database browser flow passed, including project
  creation through Support, verified remaining allowance, preview/confirm of a
  test event, changed quota, stale activity/recovery, session tamper rejection
  and 320–1440px checks. No real emails, purchases or external deliveries were
  triggered by this isolated test fixture.
- TypeScript, copy audit, generated CSS sync and migration checks passed.
  Browser/worker builds and package validation must stay green before promotion.

Production backup/key recovery, WAF/origin and egress validation, longer
capacity/availability evidence and independent inbound security review remain
separate release gates. No production settings or incoming activation changed.
