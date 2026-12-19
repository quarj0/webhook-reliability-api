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
| Replies and private notes | `POST /internal/operator/support/{id}/reply/`: `{version,body,isNote,emailIfOffline?}`. Reuses the locked ticket version, assigned-staff guard, audit record and existing notification outbox. A private note never emails the customer; resolved/closed tickets require a reopen first. The response returns the new version and an explicit email outcome when requested. |
| Workspaces | `GET /internal/operator/workspaces/` supports pagination, search, plan and active/suspended filters. Accepted totals are shown only for complete calendar-month ledger coverage; Flex shows unreserved credits. `?view=go_allowance&workspace={id}` reads bounded [Go reservation and confirmed publication evidence](OPS_GO_ALLOWANCE_EVIDENCE.md) and never reports reserved units as confirmed live capacity. Credentials and receiver URLs are omitted. |
| Workspace actions | Supervisor-only `POST /internal/operator/workspaces/{slug}/actions/` supports `grant_flex_credits` on one unambiguously active Flex subscription or `override_monthly_quota` on the current Free calendar month. Both require a workspace ID matching the slug, a request UUID, integer amount and reason. Quota overrides also require the displayed quota and month. Existing usage is never reset. The actions reject Go-authoritative, ambiguous and externally billed workspaces. |
| Runtime holds | `suspend_workspace` / `restore_workspace` on the workspace action route require `{workspaceId,requestId,action,reason}`. `POST /internal/operator/delivery/destinations/{id}/pause/` additionally requires `projectId` with `pause_destination` or `resume_destination`. Restoring or resuming requires the exact current hold version. The Django-only rollout flag defaults off; both commands preserve backlog and expose the in-flight caveat. Go-authoritative runtime changes are refused. A separate default-off Go destination path queues pause and version-bound resume (202). An exact retry returns a historical database fence receipt (200) only after the dedicated publisher confirms it; this makes no fleet-wide claim. Resume does not re-enable an independently disabled destination. Unconfirmed requests are not assumed to have failed after the deadline. |
| Billing | `GET /internal/operator/billing/` lists bounded flagged GHS refunds and expiring Team passes. Supervisor-only `POST /internal/operator/billing/refunds/{id}/` accepts `{status,note,version,providerUpdatedAt}` and records an internal approve/review/dismiss decision. It never requests a refund or changes payment, entitlement, or reconciliation state. |
| Delivery | `GET /internal/operator/delivery/` returns bounded, redacted recent Django failure metadata and explicit coverage. `?project={id}` reads a single Go-authoritative Production project when applicable via its existing scoped history bridge (last seven UTC calendar days); otherwise it filters Django to the selected project. `?view=queue&project={id}` reads one Go-authoritative queue. `?view=queue_inventory` pages Production projects and reads queue gauges from Django only while Django is authoritative; Go rows guide operators to the project-scoped queue and never show false zeroes. For an already-authorized polling destination, the separate [project/group view](OPS_POLLING_GROUP_DIAGNOSTICS.md) reads actual retained backlog and retention gaps; it cannot commission streams. `?view=go_fleet_queue` provides [bounded Go queue pages](OPS_GO_DELIVERY_READ_SCOPE.md) via an optional, function-only private read identity. It does not claim a full fleet aggregate. |
| Incident log | `GET/POST /internal/operator/incidents/`, `POST /internal/operator/incidents/{id}/`. Supervisor-only writes with a caller UUID for idempotent creation and an exact version for updates. Private record writes do not publish; `publishedToStatusPage` only reflects a confirmed provider receipt. |
| Maintenance | `GET/POST /internal/operator/maintenance/`, `POST /internal/operator/maintenance/{id}/` to idempotently record completion. Supervisor-only writes. Validates and records the window privately. |
| Public status | Separate `GET/POST /internal/operator/{incidents\|maintenance}/{id}/publish/` returns publication state or submits explicitly approved public copy as a supervisor. Read-only provider list/detail is separately scoped. Publication is disabled by default; an uncertain receipt blocks blind retries. See [status publication contract](OPS_PUBLIC_STATUS_PUBLICATION.md). |
| Audit | The existing `GET /internal/operator/audit/` keeps legacy fields and adds the redesigned timestamp, actor, category, action, target and reason fields. Supports category/search before pagination. Audit projections do not include raw note or message text. |

## Still needed for live parity

- Connect the new UI to the responses. It must distinguish missing or incomplete
  telemetry from zero; a public support reply sets waiting-on-user and a customer
  reply clears it. The API cannot infer live presence or send a presence-based
  email when presence is unknown; explicit email-only tickets keep their normal
  routing.
- Establish a fleet-wide Go diagnostics and usage contract and commission the
  polling runtime. Project-scoped Go reads do not imply fleet coverage. Failed
  delivery history must not guess a terminal timestamp or HTTP status.
- Implement the same operator hold intent in Django and Go admission, dispatch,
  and configuration publishing; keep Go-authoritative suspend/resume and destination safety
  controls unavailable until the data plane can confirm a non-destructive hold. Existing disabling can make pending work fail permanently; it is not a
  substitute. Credit/quota changes need equivalent authority checks and allocation
  propagation for Go workspaces; the Django-only actions refuse rather than claim
  that a ledger edit changed live Go capacity.
- Configure and verify Better Stack with a disposable status page and explicit
  approval before exercising publication externally. An uncertain provider outcome
  requires reconciliation, never an automatic repeat.
- Perform signed-in staging acceptance with disposable operator, supervisor and
  non-staff accounts once both the backend and redesign are available. Do not use
  production customer records or perform production mutations.
