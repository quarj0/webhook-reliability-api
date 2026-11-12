# Neon Free and idle database compute

The production primary remains unchanged until the coordinated migration and
recovery checks in `NEON_PRIMARY_SUPABASE_BACKUPS.md` pass. Free is an accepted
deployment choice; it is not an assurance that production traffic fits a quota.

Set `WEBHOOK_DATABASE_IDLE_MODE=1` in the production Coolify resource for API,
worker, Beat and database gateway, then deploy this revision. Keep the same
keyring, encrypted writes, plaintext reads disabled and isolation start command.
Do not change `DATABASE_URL` as part of enabling this mode.

In this mode:

- Beat still proves the Redis/broker/worker pipeline every minute, but SQL health
  probes run at most once per API/worker route per six-hour window. Concurrent
  readiness/status requests reuse the sample, including a failed sample.
- Queue recovery, Support notification outbox and failure-alert maintenance run
  together at minute 0 and 30. Daily billing expiration and retention stay daily.
  New events and their normal delivery/retry tasks still run immediately.
- Docker's gateway health check verifies only the private listener without
  opening upstream PostgreSQL. Worker SQL samples and the explicit deployment
  hook still verify SQL/TLS through that route. The worker retains its private
  networks; this mode does not allow direct Internet/database bypass.
- `/ready/` and `/status/` expose database sample time and interval. The public
  status page retains the database sample time rather than presenting each HTTP
  refresh as a new SQL check. Health samples expire at the next six-hour window;
  missing samples or cache failures fail closed.

Set `WEBHOOK_DATABASE_PROBE_INTERVAL_SECONDS` to `21600` for six hours (the
idle-mode default), `43200` for twelve hours or `86400` for daily probes. Shorter
1800, 3600 and 7200 second options are also supported. Status-page focus,
manual refresh, Better Stack and Slack integrations using these health endpoints
reuse the same samples; no caller can force a fresh SQL probe.

Expect dedicated database failure detection to take up to the configured probe
interval. Once a failure is known, probes retry after a one-minute backoff so a
recovered database does not remain blocked behind an hours-old failed sample.
Concurrent checks still share the failed sample during that backoff. Interrupted
broker-publication recovery can take up to 30 minutes,
plus queue backlog. Support and failure-alert
notifications can also wait until the next maintenance window. Ordinary retries
keep their existing delay schedule. An idle Neon compute can add cold-start
latency to the first real request. This is a cost/recovery tradeoff, not a
high-availability configuration.

Keep the existing Better Stack HTTP monitors; they now reuse the sampled SQL
results. Avoid additional independent SQL probes, database-backed status tools
or five-minute backups that would keep compute awake. Schedule backups with the
maintenance windows where possible, after a real upload/restore is verified.

Neon's current Free allowance is 100 CU-hours per project per month. At 0.25 CU,
five active minutes each half hour is approximately 30 CU-hours per 30 days,
before real traffic, overlapping work, backup duration or larger compute sizes.
This is an estimate, not a cap or measured consumption. Real usage can keep the
database continuously active and exhaust the allowance, suspending connections.
Check Neon usage after deployment and after traffic increases. No paid upgrade
or billing change is performed by this flag.

Set `WEBHOOK_DATABASE_IDLE_MODE=0` and redeploy all services to restore live SQL
probes and the normal one-minute recovery schedule. Use that mode when shorter
recovery is needed and the compute budget supports it.

Provider reference: https://neon.com/faqs/free-plan-limits-and-quotas
