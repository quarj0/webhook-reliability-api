# Better Stack staging acceptance and production setup

Use **Uptime monitoring** and **On-call & Incident management**. No cloud,
log-shipping or infrastructure integration is required for public HTTPS checks.
Keep Cloudflare monitoring for internal reliability evidence. Better Stack at
https://status.hookstride.com/ is the sole public status page, including uptime,
incidents and maintenance. The legacy frontend /status redirects there.

## Staging first

Create HTTP monitors expecting **200**, with redirects disabled where the UI
supports it. Use the shortest check interval included in the chosen plan;
confirm two failed checks before alerting and enable recovery notifications.
Keep a record of the actual interval and detection delay; do not assume a paid
feature is available. Configure email notifications to
`support@hookstride.com` and complete any recipient verification.
Ensure this mailbox is actually read or forwards to an operator.

| Name | URL | What it checks |
| --- | --- | --- |
| Staging API | `https://api-dev.hookstride.com/health/` | API process reachable |
| Staging readiness | `https://api-dev.hookstride.com/ready/` | Required dependencies reachable |
| Monitor scheduler | `https://monitor.hookstride.com/fresh` | Persisted sample no older than 15 minutes |
| Alert drill | `https://hookstride-monitor-canary.addochris993.workers.dev/health` | Disposable check for failure/recovery notification testing |

`/fresh` does not collect samples on reads. It returns 503 before the first
sample or when observations are stale/future-dated, and has `Cache-Control:
no-store`. Thus a responding Worker with a dead scheduler cannot stay green.
The Cloudflare monitor's four health probes are not a signed-delivery canary.

### Alert drill

1. Let the Alert drill monitor become healthy at `/health`.
2. Change **only that monitor's URL** to the same origin's `/fail` (always 503).
3. Wait for a real incident and verify receipt at the configured mailbox.
   Record failure, detection and mail receipt UTC timestamps and incident ID.
4. Restore its URL to `/health`. Verify recovery notification and timestamps.
5. Check that `/fresh` is monitored independently of API health. For a true
   scheduler-silence drill, use a disposable copy of the monitor with its cron
   and alarm disabled; never stop the evidence-collecting production monitor.

The canary has no credentials, mutable controls, databases or connection to
Hookstride deliveries. No API process needs to be stopped to test alerts.
A provider's “send test notification” button alone does not verify detection.
Monitor URL changes test alert delivery/recovery; a scheduler-silence drill
remains a separate acceptance item.

## Production after staging alerts pass

Add `https://hookstride.com/`, `https://api.hookstride.com/health/`,
`https://api.hookstride.com/ready/`, and `https://api.hookstride.com/status/`.
For JSON checks, expect respectively `ok`, `ready`, `operational` in `status`
where content matching is supported. Keep the monitor-scheduler check.
Do not share staging incidents publicly as production outages. Do not upload
project API keys, signing secrets or customer event bodies to Better Stack.

No monitoring subscription has been purchased by this change. Operators choose
the plan and verify what it includes. Multiple provider regions, escalation
and mailbox routing are configuration that must be tested in that account.
Actual monitoring, email acceptance and delivery depend on Better Stack and
the recipient mail system. Uptime percentages require elapsed observation time.

## Acceptance record

Record account/team, monitor IDs, enabled regions, interval, notification policy,
verified recipient, incident/recovery timestamps and operator acknowledgement.
Never include API tokens or mailbox credentials. On 2026-11-11, the operator
confirmed the staging API monitor, the `/fresh` monitor, and receipt of both
failure and recovery emails at `support@hookstride.com` after the canary URL
drill. The canary screenshot showed a three-minute interval. Exact receipt
times, monitor/incident IDs and complete region configuration were not supplied;
there is no measured detection or acknowledgement SLO. Functional detection
and email recovery are verified by operator report; an actual stopped-scheduler
drill and escalation timing remain unverified.

An independent security review, production
network/WAF evidence, measured sustained capacity and backup recovery objectives
remain separate launch gates.
