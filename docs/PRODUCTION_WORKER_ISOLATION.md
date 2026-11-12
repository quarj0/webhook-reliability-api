# Production worker isolation

The production worker was able to reach public HTTPS directly despite using
Squid for deliveries. The new topology gives that worker only internal Docker
networks. Squid remains the HTTP gateway; a separate bounded TCP service forwards
only to the operator-configured PostgreSQL host and port. No new credentials,
database migration, public listener or paid service is required.

The database URL and its TLS policy stay unchanged. Libpq retains the provider
hostname for SNI and certificate checks while connecting through private
`10.240.242.4:5432`. The gateway forwards encrypted bytes to the original host
and port, including a provider's nonstandard port. API, beat and migrate keep
their existing direct database paths. The gateway receives the database URL,
but no signing keyring. The worker's database connection timeout is bounded;
its heartbeat now checks its own SQL path before reporting a healthy pipeline.

## Deployment prerequisite

Coolify previously attached an external network even to an explicitly internal
worker. The worker now refuses to consume tasks while it has a default route.
The deployment helper verifies a healthy database gateway for the same database
and shared private network **before** stopping the worker and removing any
external attachments. It then checks SQL, TLS, denied targets, public HTTPS
through Squid and blocked direct Internet access. It changes only the selected
worker's network attachments; it does not edit volumes, firewall rules or other
services. Existing staging behavior requires its staging profile as before.

Before merging this change into production, save the following **Docker Compose
Custom Start Command** in production Coolify resource
`jh4whw2f64sh4pha1852cpeb`. Save without deploying the previous revision: the new
gateway/profile arrives with this change.

```sh
docker compose --project-name jh4whw2f64sh4pha1852cpeb up -d && sh deploy/egress/enforce_worker_isolation.sh jh4whw2f64sh4pha1852cpeb --repair --production
```

Keep the same private `WEBHOOK_SIGNING_KEYS`, encrypted write mode and
`WEBHOOK_SIGNING_ALLOW_PLAINTEXT=0`. No Reload Compose or key regeneration is
needed. Keep the existing backup and private recovery copy.

## Acceptance after deployment

The deployment must finish with both PostgreSQL gateway PASS lines and the
production egress smoke-check PASS lines, including **direct worker Internet
access is blocked**. Verify the actual running worker rather than an API shell.
If an automatic deployment is still running, wait for it before selecting its
new worker terminal. A public readiness response alone cannot certify worker
network isolation or private encryption settings.

In the production worker terminal:

```sh
python deploy/egress/database_gateway.py --check-worker
python deploy/egress/smoke_check.py --production
python manage.py shell -c 'from django.conf import settings; from django.core.management import call_command; print("write mode:",settings.WEBHOOK_SIGNING_WRITE_MODE); print("plaintext reads:",settings.WEBHOOK_SIGNING_ALLOW_PLAINTEXT); call_command("protect_signing_secrets")'
```

Require encrypted writes, plaintext reads False, and zero legacy/invalid rows.
Also verify `/ready/` and `/status/` recover to HTTP 200, and gateway/worker
remain healthy across a subsequent deployment. A gateway outage should degrade
pipeline status even while the API's own database connection stays healthy.
Do not deliberately interrupt the live production database gateway to test
this; the disposable CI rehearsal covers that failure.

## Rollback

If the new gateway cannot establish its configured SQL/TLS connection, the
helper refuses to detach networks. Inspect the gateway's type-only error and
provider connectivity privately; never paste its environment or database URL.
Do not manually detach the old worker's external network.

Roll back the application revision **and** Custom Start Command together.
Use a previously deployed compatible encrypted-reader revision (for example
`6475446`), restore its Compose file and ordinary start command:

```sh
docker compose --project-name jh4whw2f64sh4pha1852cpeb up -d
```

Preserve the same keyring, encrypted write mode and strict reads. An older
plaintext-only image cannot read the backfilled secrets. This network rollback
does not require restoring the database or deleting Redis data. It restores
the known direct-egress gap, so public inbound must remain disabled. Recheck
database/cache/pipeline health and existing outbound deliveries after rollback.

## Validation scope

Local Python 3.14.6/PostgreSQL 17 validation passed 660 tests and 205 subtests.
The disposable Docker rehearsal used a real TLS PostgreSQL server on upstream
port 55432, `verify-full`, required channel binding, real Django migrations,
Redis and a Celery database task. It verified refusal of a platform-added
uplink, the real shell repair hook, proxy protections, gateway outage health
degradation, refusal to mutate networks while the gateway was unavailable,
gateway restart/repeated repair, and rejection of a wrong TLS hostname.

CI builds the exact candidate image and repeats this rehearsal on a disposable
rootless engine before production deployment can be queued. These synthetic
checks do not establish live production acceptance, maximum capacity, an SLA,
an actual production backup restore or approval to enable public inbound.
