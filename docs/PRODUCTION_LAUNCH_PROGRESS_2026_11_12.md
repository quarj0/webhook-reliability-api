# Production launch progress — 12 November 2026

The verified development features are merged into production `main` through
PRs #249, #250 and #251. Public frontend and API behavior, CLI publication and
recurring dependency audits passed. Public inbound remains default-off; this
record does not establish an SLA or unrestricted inbound-launch approval.

## Completed acceptance

- Production has the localized currency controls, responsive public layouts,
  queue/Support improvements, scoped history deletion and automatic complete
  pasted-code submission. Public pages fit 320, 390, 768 and 1440 pixels with
  no observed horizontal overflow or page errors. Currency choices persisted.
- The live pasted-code checks used intercepted authentication responses to
  verify the deployed client submits once. Successful email/MFA authentication
  was separately exercised against the isolated real backend. No customer
  credentials or real email codes were used for those browser fixtures.
- One owned disposable anonymous production greeting was actually deleted.
  Its old conversation capability returned 403 and the chat stayed absent after
  reload. Customer conversations and Support tickets were not modified.
- Production API, database/cache readiness and delivery-pipeline checks return
  healthy results. Observed status history is connected to the production site;
  unknown coverage remains unknown rather than invented uptime.
- `hookstride-cli` **0.3.2** is published on PyPI from main commit `9b438de`.
  The release workflow passed validation, packaging, provenance and OIDC upload.
  A clean Python 3.12 installation from PyPI reported `hookstride 0.3.2` and
  passed read-only production `status --pipeline`. Existing users can run
  `uv tool upgrade hookstride-cli` or their usual pip/pipx upgrade command.
- The dependency audit now runs on the existing isolated CI runner without
  GitHub-hosted runner billing. Fork/PR execution is excluded. Workflow
  `43178584076` passed: backend 60 packages, CLI 22 packages and npm reported
  zero known advisory findings. Existing optional frontend component-lint
  findings are separate and are not claimed fixed by the advisory audit.
- Production Compose omits the unused billing catalog override and API-rate
  variable. Built-in GHS plans and the 600/minute project throttle apply.

## Extended staging workload

A bounded 0.5-events/second workload confirmed **900/900** signed deliveries
in **1,833.973 seconds** (30 minutes 34 seconds), with no admission failures,
ambiguous acknowledgements or unconfirmed events. Forty-two queue observations
covered the latter portion: sampled pending/due/delivering peaks were one,
with no observed expired leases or blocked credentials. Sampled maxima do not
bound every instant of the run.

Ten two-destination fan-outs then created exactly **20 event units**. Thirty
concurrent duplicate requests reused the same event IDs, and ten changed-payload
requests returned 409. Nineteen events received verified signed receipts; one
deliberate HTTP 400 rejection failed independently as expected. Four 503 and
four 429 responses recovered through retry. The final queue was empty and the
owned secondary destination was paused. These tests changed no production
customer events or billing and do not establish maximum sustained capacity.

See [the structured evidence](../ops/reliability/evidence/production-promotion-2026-11-12.json).
The execution workspace was refreshed later in the task: earlier raw local
workload/browser artifacts are no longer retained. The record explicitly uses
results and SHA-256 hashes captured in the task conversation before that
refresh. GitHub CI/release records and PyPI artifacts remain independently
available. Do not claim that missing raw files were recovered or rerun.

## Production encryption cutover passed

The operator confirmed a production backup and a separately retained wrapping
keyring recovery copy. Early backfill attempts correctly refused while the
running API still used `legacy`, without changing any rows.

A later private host check confirmed production now uses encrypted writes with
plaintext compatibility enabled. Staging retains encrypted writes and strict
reads. The three API stacks have different database connection-target
fingerprints; no matching target was observed for the older stack.

The operator subsequently completed the production backfill: one encrypted
destination, zero legacy/invalid rows, and a second dry check making no changes.
The operator then disabled plaintext compatibility and verified the actual
production worker: encrypted writes, `plaintext reads: False`, one encrypted
destination and zero legacy/invalid rows. Strict-read acceptance passes. Public
health alone was not used to certify the private setting. Follow [the production runbook](PRODUCTION_RELEASE_2026_11.md)
and [signing-key operations](SIGNING_KEY_OPERATIONS.md). Preserve the receiver's
existing HMAC key and the same wrapping keyring throughout.

## Confirmed production egress gap

The actual worker passed proxy private-address, metadata, HTTP-method and IPv6
checks, and public HTTPS through Squid. Its direct Internet check failed: the
worker can bypass the proxy through an external network. Public inbound must
remain disabled while a tested isolation change preserves external PostgreSQL
access. Do not detach production networks using the staging-only repair hook.

A candidate isolation topology and failover rehearsal are now available in
[the production worker runbook](PRODUCTION_WORKER_ISOLATION.md). It preserves
external PostgreSQL through a private, fixed-target TLS pass-through gateway.
The local rehearsal passes; the production gap remains open until the exact
candidate passes CI, the required start command is saved, deployment completes,
and the actual production worker passes the same checks.

One status HTTP 503 was observed during deployment checks; the immediate
follow-up at 13:11:38 UTC had healthy API, database/cache and pipeline results.
Neither an exact outage duration nor its cause was measured.

## Remaining external gates

- Restore an actual scheduled production backup with the separately restored
  keyring in isolation, verify signatures, and agree recovery objectives.
- Run the actual worker's read-only production egress profile and inspect the
  network/firewall while preserving external database connectivity. The new
  `python deploy/egress/smoke_check.py --production` uses the production proxy
  and its existing legacy port policy; it never repairs or detaches networks.
- Verify the actual trusted proxy chain, origin restrictions, WAF rules,
  forged-header rejection and independent client throttle budgets.
- Finish timed alert acknowledgement/region evidence and the disposable
  stopped-scheduler drill. Functional incident/recovery email delivery was
  confirmed earlier; exact timing is not established.
- Continue honest 1/7/30-day observations. Complete an independent inbound
  security review before enabling public incoming traffic.

Hosted-only deployment, bounded transforms, fewer native integrations and a
newer ecosystem remain product limits. Operational history and community size
cannot be created by a source-code promotion.
