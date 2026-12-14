# Hookstride production release — 12 November 2026

This release combines backend development `fea7d9c` and frontend development
`1edf664`. Production promotion was requested by the operator on 12 November.
Preparation or a successful merge does not establish deployment acceptance.

## Resulting behavior

- Delivery recovery, payload validation, encrypted destination credentials,
  queue metrics and redacted activity/export improvements.
- Location-based GHS/EUR/USD display, manual override, dated estimates and
  explicit GHS settlement; historical payments retain their recorded currency.
- Responsive dashboard and Support, permission-checked action previews and
  confirmations, verified read-only billing facts, scoped history deletion.
- Complete pasted email/MFA/recovery codes verify automatically. Protected
  credential/ownership confirmations and duplicate-submission guards remain.
- CLI 0.3.2 adds pipeline checks, queue metrics, exports and the same confirmed
  action protocol. Publishing the package is a separate release step.
- Independent observed status history is connected to the production frontend;
  missing observations remain unknown rather than fabricated uptime.

Incoming webhooks and unreleased local forwarding retain their default-off
feature flags. This promotion does not authorize public inbound activation.

## Before merging main

1. Inspect the combined release, pass Python 3.14.6/PostgreSQL tests, CLI tests,
   lockfile/schema/migration checks, both frontend builds, browser tests and
   cross-stack integration. Retain CI results for the exact release commit.
2. Confirm a current production database backup and a separately retained,
   production-specific wrapping keyring. Configure `WEBHOOK_SIGNING_KEYS` and
   `WEBHOOK_SIGNING_ACTIVE_KEY_ID=k1` privately for API, worker, beat and migrate.
   Never copy the staging keyring into production or paste keys into a PR/chat.
3. For the first rolling upgrade, explicitly configure
   `WEBHOOK_SIGNING_WRITE_MODE=legacy` and
   `WEBHOOK_SIGNING_ALLOW_PLAINTEXT=1` on every service. Old plaintext-only
   readers must be replaced before any ciphertext-only write or backfill.
   Do not count this temporary compatibility phase as encrypted readiness.
4. Preserve production's external database networking. Do not reuse staging's
   network-detachment hook against production. Keep public ingress disabled.

Production Compose does not expose `WEBHOOK_API_RATE` or `BILLING_PLANS_JSON`.
The application uses its built-in 600/minute project API throttle and GHS plan
catalog. The operator explicitly requested removal of these unused overrides.

CI builds the production image and rehearses worker isolation on main and the
trusted `fix/production-worker-isolation` candidate branch. A successful main
CI run can queue Coolify automatically; Cloudflare builds the frontend
separately. Do not merge before the environment prerequisites are ready.
The later [production isolation runbook](PRODUCTION_WORKER_ISOLATION.md) adds a
required production Custom Start Command before that topology is promoted;
do not substitute the staging-only network hook.

## Deployment and encryption cutover

1. Record the main merge SHA, Coolify deployment result and Cloudflare Worker
   build/version. Confirm API, worker, beat, Redis and migrate all use the new
   revision and that migrations completed. A queued deployment is not success.
2. In the production API terminal, run `python manage.py protect_signing_secrets`
   to validate the private keyring and inspect counts without exposing keys.
3. Once all old readers are gone, set `WEBHOOK_SIGNING_WRITE_MODE=encrypted`
   everywhere, retain `WEBHOOK_SIGNING_ALLOW_PLAINTEXT=1`, and deploy. Then run:

   ```sh
   python manage.py protect_signing_secrets --all-projects --execute
   python manage.py protect_signing_secrets
   ```

4. Require zero legacy and invalid rows. Set
   `WEBHOOK_SIGNING_ALLOW_PLAINTEXT=0` everywhere and redeploy. Verify the actual
   running settings and counts, then run the deploy system checks. See
   [signing-key operations](SIGNING_KEY_OPERATIONS.md) for failure/rotation rules.
5. Check public health, dependency readiness, pipeline readiness and current
   status. Verify login/MFA, Support, historical status, mobile layouts and the
   operator's already-working purchase flow without performing a real purchase.
   Use an owned production test project for a signed-delivery receipt check;
   a staging key must never be sent to production.

## Remaining launch acceptance

| Gate | Evidence required |
| --- | --- |
| Production recovery | Restore an actual scheduled DB backup with the separately restored keyring in isolation; verify original receiver signatures and agree RPO/RTO |
| Worker isolation | Production network/firewall evidence, external DB reachability, SSRF/proxy denials and blocked direct Internet; do not infer this from staging |
| Edge/client identity | Real proxy topology, origin restrictions, WAF rules, forged-header rejection and two independent client throttle budgets |
| Independent alerts | Production monitors, regions/intervals, incident IDs and acknowledgement timing; disposable stopped-scheduler drill |
| Capacity | Longer receipt-confirmed staging soak plus representative duplicates/fan-out and connection observations; no unmeasured maximum-capacity claim |
| Availability | Continued 1/7/30-day sampling with adequate coverage; unknown gaps remain unknown |
| Public inbound | Independent security review and recorded approval after the mandatory environment checks |

The monitor storage outage recovered on 12 November, and the original queued
staging event subsequently delivered with a verified signed receipt. That gate
is no longer waiting on account quota recovery. The earlier canary failure and
recovery emails and real quota-incident email were confirmed by the operator;
exact detection/acknowledgement timings remain unmeasured.

## CLI publication

After the compatible production API passes acceptance, create a stable
`cli-v0.3.2` release at the tested main commit. The existing owner-only workflow
validates, builds and publishes through the named `pypi` environment and
OIDC Trusted Publishing. Observe any required environment review, confirm the
actual PyPI version, then install from PyPI in a clean environment and run
`hookstride --version` and read-only production status checks. Do not advertise
new commands as published until the upload and fresh install pass.

## Rollback

Before encrypted writes, retain the prior known-good Coolify/Cloudflare versions
and the database backup. After ciphertext writes, application rollback must
retain compatible readers and the keyring. Do not deploy an old plaintext-only
binary or silently restore an old DB snapshot over newly accepted events.
Migration rollback refuses to drop encrypted credentials. Never reset customer
billing or rotate receiver HMAC keys to conceal a wrapping-key problem.
