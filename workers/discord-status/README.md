# Hookstride service status to Discord

A dedicated Cloudflare Worker polls Hookstride's Better Stack JSON page every five minutes. It does not use the Hookstride VPS, a public Worker route, or a new paid service. Its one SQLite-backed Durable Object retains the last valid snapshot. This design fits the Workers Free plan; keep the Cloudflare account on Free for this deployment.

The first valid poll sets a silent baseline. Later, the Worker sends one embed per observed aggregate or known component transition, including outage, degraded performance, maintenance and recovery. It never uses historical incidents, announcements, or an inaccessible feed to declare an outage. Unrecognized or invalid responses leave the last valid snapshot untouched. A change that begins and ends entirely between polls may not be observed.

The Worker records each valid transition before sending to avoid duplicate posts even after a restart or ambiguous Discord response. An unconfirmed post is not automatically retried; check Worker logs for the outcome code and refer users to the Better Stack page. Recovery is based on Better Stack, not on whether a Discord message landed.

## Deploy after approval and merge

Set repository variable **CLOUDFLARE_ACCOUNT_ID** and repository secret **CLOUDFLARE_STATUS_API_TOKEN** (Cloudflare Workers Scripts Edit on the intended account). The existing **DISCORD_STATUS_WEBHOOK_URL** must point to the incoming webhook for **#service-status**. Do not re-enter the Discord URL anywhere else.

Run **Hookstride Discord status Worker** from **main** in GitHub Actions. It runs the tests and dry run first, then provisions the existing GitHub secret as an encrypted Worker secret alongside the Worker code. PR builds never get credentials or post to Discord. The first production scheduled event should log a baseline with no message. Use the Worker's Triggers and Logs views to verify the cron and subsequent poll outcomes. To stop notifications, remove the cron trigger; leave the Durable Object intact if you intend to resume.
