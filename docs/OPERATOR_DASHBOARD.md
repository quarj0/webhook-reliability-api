# Hookstride operations dashboard

`ops.hookstride.com` is a separate Cloudflare Worker in the production
`hookstride.com` account. The customer dashboard still serves individual
projects. The operator Worker fetches a read-only aggregate from the production
API and never receives a database connection string or recovery key.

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
   identity against the allowlist. Workspace membership, customer sessions
   and API keys cannot grant access. Leave the test-workspace list blank
   if you have none. Add known demo and synthetic workspaces before using
   this report to measure adoption. Find the workspace ID as `account_id`
   in `hookstride --json projects list` for a project in that workspace.
3. In **Workers & Pages**, connect the repository to a new Worker called
   `hookstride-operator`. Set the production branch to `main`, root directory
   to `ops/operator`, leave the build command blank, and use this deploy command:

   ```sh
   npx --yes wrangler@4.160.0 deploy --config wrangler.jsonc
   ```

   The config pins the production account, declares the custom domain, disables
   `workers.dev` and preview URLs, and binds the existing private
   `hookstride-backups` R2 bucket. Create the Access policy before deploying
   the Worker. From an authenticated terminal the same command can be run in
   `ops/operator`. Use a production account identity and never put a deployment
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

## Deployment order for independent health

Deploy the production API revision with the authenticated `scope=health` probe before the Worker revision. Older API revisions do not implement the probe and the independent health widget will report unavailable. The Worker keeps the original combined report contract for existing clients. The new UI requests historical analytics and health independently, without persisting operator data in browser storage. Explicit authorization rejection clears both widgets.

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
- All displayed values and CSV rows are aggregates. The dashboard exposes no
  tenant names, customer payloads, signing credentials, ticket text or backup
  object keys. Both API and Worker responses are private and non-cacheable.

- Customer capacity counts enabled workspaces/projects and fixed active subscription plan categories, excluding configured test workspaces. Other/unassigned includes projects without an active free, flex or team subscription. These are current counts, not usage history.
- Host resource utilization, Go delivery metrics, alert usage, incident history, audit logs and restore evidence are not present in the inspected production aggregate contract. Integrate only with authenticated, bounded telemetry sources; never substitute synthetic production metrics.
