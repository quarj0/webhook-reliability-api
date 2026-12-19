# Ops redesign API contract

Source of truth: `frontend-dev@fde6f4376`, `ops/operator/web`. The new
Next app is a preview. Its state hook only calls the overview endpoint in
live mode; the other controls currently change sample data. This backend
branch does not flip that flag or change the dashboard design.

## Implemented in this backend branch

All APIs use the existing dedicated Cloudflare Access assertion, unique
active staff mapping, throttles and private/no-store responses. The Worker
forwards only the explicit redesigned paths, validates same-origin JSON
mutations, and never forwards the browser's cookie. Legacy desk routes
remain intact. Write actions below are available to the app only after the
app actually connects them.

| Screen | API contract |
| --- | --- |
| Overview and system health | Existing `GET /api/overview?days=1\|7\|30` and `GET /api/health`. Preserve existing aggregate definitions and backup health semantics. |
| Support inbox | `GET /internal/operator/support/` returns paginated `threads`; filters include priority, status, and assignment. `GET /internal/operator/support/{id}/` returns a private thread and opaque timeline IDs. `POST` to the detail returns a new version after claim, priority change, resolution or explicit reopen with private reason. It accepts `version, action` and the applicable `priority` or `reason`. |
| Replies and private notes | `POST /internal/operator/support/{id}/reply/`: `{version,body,isNote}`. Reuses the locked ticket version, assigned-staff guard, audit record and existing notification outbox. A private note never emails the customer; resolved/closed tickets require a reopen first. The response returns the new version. |
| Workspaces | `GET /internal/operator/workspaces/` uses bounded rows and exact slug/name search. Shows current entitlement, project and destination summaries. Credentials and receiver URLs are omitted. |
| Billing | `GET /internal/operator/billing/` lists bounded flagged GHS refunds and expiring Team passes. Supervisor-only `POST /internal/operator/billing/refunds/{id}/` accepts `{status,note,version,providerUpdatedAt}` and records an internal approve/review/dismiss decision. It never requests a refund or changes payment, entitlement, or reconciliation state. |
| Delivery | `GET /internal/operator/delivery/` returns bounded, redacted recent Django failure metadata and explicit coverage. `?project={id}` reads a single Go-authoritative Production project when applicable via its existing scoped history bridge (last seven UTC calendar days); otherwise it filters Django to the selected project. This is not a fleet-wide feed or polling metrics. |
| Incident log | `GET/POST /internal/operator/incidents/`, `POST /internal/operator/incidents/{id}/`. Supervisor-only writes with a caller UUID for idempotent creation and an exact version for updates. Returns private operator timeline and `publishedToStatusPage: false`. |
| Maintenance | `GET/POST /internal/operator/maintenance/`, `POST /internal/operator/maintenance/{id}/` to idempotently record completion. Supervisor-only writes. Validate the window and never publish a public notice. |
| Audit | The existing `GET /internal/operator/audit/` keeps legacy fields and adds the redesigned timestamp, actor, category, action, target and reason fields. Audit projections do not include raw note or message text. |

## Still needed for live parity

- Connect the new UI to the responses above. It must tolerate explicit null
  for unavailable presence, unread counts, account-wide accepted usage,
  Flex balances, and unverified traffic/risk rather than render sample
  values as real. The existing ticket state does not reliably distinguish
  waiting for a customer from work in progress. Presence and offline delivery
  behavior are not inferred from a missing heartbeat or a UI checkbox.
- Establish a fleet-wide, bounded Go diagnostics/usage read contract and a
  real polling runtime before exposing fleet-wide metrics. The default
  failed-delivery list remains Django-only; selected-project Go reads do not
  guess a terminal timestamp or HTTP status from the history summary.
- Define and review workspace suspension, quota/credit override, destination
  pause/resume contracts separately. They must use the
  authoritative runtime/ledgers with explicit authorization, approval and
  idempotency rather than changing a presentation row or triggering payments
  from an Ops badge.
- Integrate incident/maintenance publication with the authoritative status
  provider separately. Private recording never implies public publication.
- Perform signed-in staging acceptance with disposable operator, supervisor
  and non-staff accounts after both the backend and dashboard are available.
  Do not use production customer records or perform production mutations.
