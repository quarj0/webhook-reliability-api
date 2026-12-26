# Hookstride operations dashboard

`ops.hookstride.com` is a separate Cloudflare Worker in the production
`hookstride.com` account. The customer dashboard still serves individual
projects. Ops serves the redesigned read-only operations shell at `/`, the existing real staff support desk at `/legacy`, and full aggregate business reporting at `/overview`. It uses fixed internal API routes and never receives a database connection string or recovery key. Better Stack and Coolify remain the monitoring and deployment tools.

## Activate in production

1. In the **production** Cloudflare account, open **Zero Trust → Access →
   Applications**. Add a **Self-hosted** application for the entire
   `ops.hookstride.com` hostname. Allow exact operator email addresses through
   an MFA-protected identity provider and use a short session (for example, one
   hour). The app should have no Bypass, Everyone or service-token policy. Copy
   its **Application Audience (AUD)** and your Zero Trust team URL.
2. In the **production API** Coolify application, add these runtime variables.
   Replace the examples with your production Access application details.
   Save and deploy the main revision containing this dashboard.

   ```dotenv
   HOOKSTRIDE_OPS_ACCESS_ISSUER=https://your-team.cloudflareaccess.com
   HOOKSTRIDE_OPS_ACCESS_AUD=<dedicated Application Audience value>
   HOOKSTRIDE_OPS_OPERATOR_EMAILS=<comma-separated exact operator email addresses>
   HOOKSTRIDE_OPS_TEST_WORKSPACE_IDS=<optional comma-separated workspace UUIDs>
   ```

   The API verifies the JWT signature, issuer, audience, expiry and human
   identity against the allowlist. For the customer support desk, the verified email must also match exactly one active Django staff user. Workspace membership, customer sessions and API keys cannot grant access. Do not automatically elevate a customer account. Leave the test-workspace list blank
   if you have none. Add known demo and synthetic workspaces before using
   this report to measure adoption. Find the workspace ID as `account_id`
   in `hookstride --json projects list` for a project in that workspace.
3. In **Workers & Pages**, connect the repository to a new Worker called
   `hookstride-operator`. Set the production branch to `main`, root directory
   to `ops/operator`, use Node.js 24 (`NODE_VERSION=24`), and set the build command to:

   ```sh
   cd web && corepack enable && pnpm install --frozen-lockfile && pnpm build
   ```

   The build creates a real Next static export in `web/out` and copies the
   existing fixed-route staff console assets from `public/` into `web/out/legacy`.
   It does not publish anything. Use this deploy command:

   ```sh
   npx --yes wrangler@4.160.0 deploy --config wrangler.jsonc
   ```

   The root now serves the redesigned operations shell. Its read-only report
   comes exclusively from the current signed production aggregate API. Delivery
   and queue figures are retained Django records, not Go fleet inventory. The
   shell deliberately does not invent unavailable detailed delivery, polling,
   billing, support, incident, workspace, or audit rows or perform local admin
   mutations. The live authorized staff console remains at `/legacy` and the
   full existing reports remain at `/overview`, with the same staff permissions
   and existing API routes. Keep this Worker on `main`, not a preview branch.
   The separate redesign API/authorization integration remains an independent
   prerequisite before enabling the new detailed controls.

   The config pins the production account, declares the custom domain, disables
   `workers.dev` and preview URLs, and binds the existing private
   `hookstride-backups` R2 bucket. Create the Access policy before deploying
   the Worker. From an authenticated terminal the build command must run first in
   `ops/operator`, then the deploy command from `ops/operator`. Use a production account identity and never put a deployment
   credential in the source, Cloudflare Worker variables, or chat.
4. For the backup signal, rebuild the separate backup image from the deployed
   revision using the [existing setup](/docs/COOLIFY_R2_BACKUPS.md). Set
   `HOOKSTRIDE_BACKUP_PUBLISH_STATUS=1` in the **backup application only** and
   redeploy it. Execute the existing backup task once. The task writes a
   private marker only after downloading and comparing the new encrypted
   archive. The Worker reads the marker and checks the archived object is
   still present. The backup tile stays unverified until it sees this marker
   and flags it overdue after 27 hours (daily schedule plus three hours of grace).

Open the domain in a private browser window to verify it requires Access
sign-in, then use an allowed operator account to check the report and download
a CSV. An unsigned GET to
`https://api.hookstride.com/internal/operator/overview/` must return 403 with
the production settings in place. Verify the dashboard shows a recent
verification time after the backup task succeeds. Restore verification is
tracked separately.

## Deployment order for customer operations

Apply support migrations 0006–0011 and all pending production migrations using the reviewed production API revision before deploying the Worker. The API must contain the staff desk routes and authenticated `scope=health` probe. Older API revisions do not implement the probe and the independent health widget will report unavailable. The Worker keeps the original combined report contract for existing clients. The new UI requests historical analytics and health independently, without persisting operator data in browser storage. Explicit authorization rejection clears both widgets.

## Reading the report

- Today, 7 days and 30 days include the current UTC day. Reports load on open
  and on request. Historical analytics do not poll or start new database jobs. The independent health feed can optionally refresh every 60 seconds while the page is visible; it revalidates operator authorization without running report aggregation. A transient
  refresh failure preserves the last successful report in memory with a stale
  warning; an explicit authorization failure clears it from view.
- Delivery outcomes follow the selected period's accepted events. The success
  rate uses completed events as its denominator. Retention limits historical
  event counts. Queue health includes test workspaces so an internal failure
  still appears in operations.
- Growth counts new user rows (excluding staff and members of configured test
  workspaces), new workspace rows and workspaces that sent events. Activation
  counts new workspaces with a delivered event in the period.
- Billing uses confirmed direct GHS charges and locally recorded processed
  refunds. Charges include those subsequently refunded. Flex reports current
  active balances. The existing ledger does not record historical debits by
  event. No other currencies, fee estimates or subscription revenue projections
  are included.
- Service checks use the existing operational status endpoint. Use the public
  status page and Better Stack for uptime and incident history.
- All displayed values and CSV rows on the business overview are aggregates. The overview exposes no
  tenant names, customer payloads, signing credentials, ticket text or backup
  object keys. Both API and Worker responses are private and non-cacheable.

- Customer capacity counts enabled workspaces/projects and fixed active subscription plan categories, excluding configured test workspaces. Other/unassigned includes projects without an active free, flex or team subscription. These are current counts, not usage history.
- Host resource utilization and incident history remain in the existing monitoring tools. Ops does not duplicate them. Go delivery records are available only after the project-scoped reader is integrated and configured; otherwise Ops reports retained Django records.

## Customer support desk

- The home page lists support tickets with server-side reference, category, status, priority and assignment filters, and bounded pagination. Operators may claim unassigned tickets and release their own. Status and public replies reuse the existing email outbox; priority changes and internal notes do not send customer messages. Writes require an exact current ticket version and are serialized by a row lock, so a stale duplicate submission cannot send the same reply twice. The customer dashboard's existing staff interface is retained for compatibility.
- Customer lookup accepts exact member email, workspace UUID, slug or name. Workspace detail exposes bounded members, projects and recent linked tickets; project investigation exposes bounded retained Django delivery records, subscriptions, charges and refunds. An individual delivery lookup must match the selected project. Raw request/response content, headers, credentials, destination URLs and provider metadata are omitted. Billing is read-only.
- Detailed reads and successful ticket mutations record the authenticated staff ID, target ID, action and time in Django's existing admin log; no customer message or secret is written to the audit record. This is operational history, not a tamper-proof external audit store. Operators must not share ticket content outside authorized support workflows.
- The Worker only proxies explicitly allowed routes. Ticket writes require same-origin JSON and a bounded body. All responses are private and non-cacheable. Explicit access rejection clears the current desk from view. No customer impersonation, credential changes, account restrictions, payment changes, or event replay are exposed here.
- Before release verify staff mapping, filters, claim/release, stale-write rejection, note/reply delivery through the existing outbox, project scoping, audit, mobile layout and the Worker asset routes. Do not deploy until backend tests and Worker/browser checks pass.

## AI-to-human support handover

Signed-in customers can request a human from the existing Support widget and choose whether to attach their AI conversation. The ticket is created in the existing support queue, and the customer opens a durable human thread in the widget. The same thread is available from My support tickets after sign-in on another device. Public staff replies and customer messages share the ticket note storage; private staff notes are not returned to the customer. While an attached ticket is active, AI chat rejects further requests for that conversation and suppresses late generated answers. The customer thread refreshes every 15 seconds only while visible; staff can refresh the selected conversation. For critical matters an operator may require email follow-up, with a public explanation and the existing HS reference. A ticket reference alone never grants access. Visitors without an authenticated customer identity continue to receive email-based support.

Apply support migrations 0006 through 0011 before deploying the API, then deploy both the customer frontend and Ops Worker. Test customer identity, project membership, private-note exclusion, duplicate submissions, human replies, history restoration and email-only escalation before release. Unread replies appear on the Support widget in the dashboard. Read receipts refer only to displayed public staff messages, and use a separate throttle from sending messages. Customers can reopen resolved in-app tickets, unless email follow-up is required or another active ticket already handles that conversation. A reopened ticket returns to the unassigned queue. Resolved and closed tickets accept one satisfaction rating from 1–5 per resolution; reopening clears that rating. Ops shows the current ticket rating. Access to project-linked ticket threads requires an active membership and active project/workspace. No notification or private ticket data is stored in browser storage.

## Stress and regression validation

Run the static build first, then `node --test ops/operator/worker.test.mjs ops/operator/frontend.test.mjs ops/operator/stress.test.mjs` for the operator Worker and frontend regression harnesses. The stress suite runs 7,000 mixed requests in waves of 100 using synthetic upstreams, checks rejected requests, non-cacheable responses, upstream failures and malformed streams, and never contacts production.

Run `uv run pytest tests/test_support_system.py tests/test_operator_dashboard.py tests/test_support_scope_stress.py` for API/security coverage, including a 375-ticket mixed-authorization queue, multi-project revocation after chat deletion, and a 10,000-case deterministic scope policy matrix. The 16-contender row-lock test requires an isolated PostgreSQL test database and skips on SQLite; never configure production database credentials for tests. Run the existing frontend support Playwright suite for the full handover, reopen, ratings, email escalation and viewport regressions. A mocked Worker or policy test is not a production latency benchmark or evidence of a passing database/browser suite.

## Expanded customer operations

- Ticket transfers: assigned operators or supervisors may transfer to unique, active Django staff included in the Cloudflare Access email allowlist. Transfers use ticket versions and log source and target IDs. The receiving operator must also be provisioned in Cloudflare Access. A staff or customer reopen cannot create a second active ticket for the same attached AI chat.
- Delivery diagnostics: the Go reader bridge uses the existing project-scoped `apps.events.go_history` read interface when that module is present and configured for a project. The Ops branch does not import the Go data-plane implementation from backend-dev; integration with that branch and a live isolated staging test are prerequisites. Django history remains identified as Django. Only allowlisted delivery metadata and fixed failure explanations reach Ops; no payloads, headers, receiver URLs or read tokens are returned.
- Support performance: rolling 1/7/30-day cohorts show outstanding and resolved tickets, first public staff reply, current measured resolution time and satisfaction. Unknown historical resolution timestamps are excluded, not fabricated. Reopening clears the current resolution time and rating. Test workspace exclusions match the existing overview configuration.
- Customer announcements: supervisors may publish expiring plain-text dashboard notices and withdraw them. Publication uses a client-generated idempotency UUID; audit entries omit notice text. The five most recent active notices appear on signed-in customer dashboards. Do not include tenant-specific data, secrets, or incident monitoring notices. No bulk email or SMS is sent; incident communications remain on status.hookstride.com.
- Account recovery: Ops records awaiting independent evidence, supervisor review required or declined on assigned account/security tickets with private notes and audit history. Filter the ticket queue by recovery stage to find requests awaiting evidence or supervisor review. These are triage states, not identity verification or reset approvals. Follow docs/MFA_RECOVERY_RUNBOOK.md; actual MFA reset, token/session revocation, identity proofing and recovery waiting periods require a separately reviewed secure implementation.

Run the existing backend, frontend, operator and integration workflows. The Ops PostgreSQL stress workflow starts a disposable PostgreSQL 18 container under the verified CI-only rootless Docker socket, using a randomly generated test password and a loopback-only ephemeral port. It must pass actual row-lock tests (16 concurrent writes and 20 rounds of competing staff reopens), mixed-access queues and new feature regressions. The Worker stress suite includes 7,000 mixed simulated requests, including 2,000 report and announcement requests. No production stress traffic is authorized.

## Release acceptance checklist

- Run the full backend test, frontend browser, cross-stack integration, rootless PostgreSQL stress and operator Worker workflows. Inspect the logs for failures and skips; do not treat a skipped test as evidence of an exercised integration. Resolve every Codex finding and re-review the final revision.
- Verify real Cloudflare Access with a staff account, a supervisor account and a non-staff account. Confirm ticket transfer targets and permissions, recovery queue filters, announcement publish/retry/withdraw, customer dashboard notices, support report periods and email routing on a synthetic staging workspace. No customer credentials or payloads may appear in responses or audit rows.
- Verify the Go history reader against the separately integrated staging data plane before claiming live Go diagnostics. If it is not configured, retain the Django source label. Do not enable a reset endpoint until the independent ownership and recovery policies are implemented and reviewed.
- Confirm the production health gate separately before deployment. Deploy the migrations and API before the compatible customer UI and Ops Worker. Roll back application/Worker revisions if the new UI fails; do not reverse migrations containing customer support records or announcements without a reviewed data-preservation plan.

## Access continuity and temporary API outages

Enroll at least two independent MFA methods through the Cloudflare Access account device-enrollment flow before relying on Ops from multiple devices. Keep the dedicated application's MFA enforcement enabled; an email PIN alone is not sufficient. A lost device should be handled through the authorized Zero Trust administrator and existing recovery procedures, not through a bypass in the Worker or backend. Keep the production staff allowlist and active Django staff mapping unchanged.

Cloudflare Access sign-in may succeed while the API is unavailable. A temporary signing-key retrieval or upstream failure returns a non-cacheable 503, without granting access to customer data. Retry reads manually when service is restored; an explicit 401/403 clears the desk. Never automatically retry a support write after an uncertain response; reload the record and verify its current version first. Use the existing service status page for incident tracking.


## Commercial settings (draft management)

The Plans & commercial settings view stores the approved initial Free, Flex
and Team proposal in PostgreSQL, including resource ceilings, retention,
feature distribution and optional notification pack values. Price fields use
integer Ghana pesewas. Existing active staff may inspect; only a unique
authenticated active superuser can save. Every changed draft requires the
current revision and records before/after commercial values in the existing
operator audit log. Unknown fields and out-of-range inputs are rejected.

Saving a draft **does not activate it**. Do not expose this as live billing
management until the combined backend/frontend release consumes versioned
commercial configuration, honors checkout snapshots and existing Team/Flex
purchases, verifies runtime enforcement and public pricing, and tests
concurrent updates. The existing checkout catalog remains authoritative.
Secrets, provider credentials, deployment and emergency safeguards remain
in Coolify. No additional commercial environment controls are introduced.
