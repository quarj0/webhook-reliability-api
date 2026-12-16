# Hookstride backend beta — Coolify, private Docker PostgreSQL + Redis

This is a **separate development backend** for the Cloudflare Vinext frontend.
It does not replace the existing production Django application, database, or
worker. Production `main` remains untouched.

## Deployment wiring

| Component            | Configuration                                                                   |
| -------------------- | ------------------------------------------------------------------------------- |
| Git repository       | `quarj0/webhook-reliability-api`                                                |
| Git branch           | **`backend-dev`** (NOT `main` or frontend `frontend-dev`)                       |
| Coolify resource     | **New** Git-based Docker Compose app, independent of production                 |
| Compose file         | `/docker-compose.api-dev.yml`                                                   |
| Base directory       | `/`                                                                             |
| Public service       | `api` on internal port `8000` only                                              |
| Example API hostname | `https://api-dev.hookstride.com` (or your chosen beta API hostname)             |
| Data services        | Private `postgres:17-alpine` and `redis:7-alpine` containers                    |
| Durable storage      | Two new Compose-owned volumes: `api_dev_postgres_data` and `api_dev_redis_data` |
| Background jobs      | Celery `worker`, Celery `beat`, and one-shot `migrate`                          |

Create the **new** Coolify app before deploying. Do not edit the existing
production Coolify resource, reuse production storage, point the dev API at
Neon production, or change production DNS.

## Coolify environment variables

Enter these **three required secrets/settings** in this new Coolify app only:

| Name                   | Value                                                                                       |
| ---------------------- | ------------------------------------------------------------------------------------------- |
| `DJANGO_SECRET_KEY`    | A new random secret of at least 50 characters (different from production)                   |
| `DJANGO_ALLOWED_HOSTS` | Your beta API hostname **without** `https://` or a port                                     |
| `POSTGRES_PASSWORD`    | A newly generated PostgreSQL password of at least 16 characters (different from production) |

Generate secrets locally with Python and paste them directly into Coolify
as secret variables. Do not include the secrets in Git, URLs, or screenshots.

```bash
python -c 'import secrets; print(secrets.token_urlsafe(64))' # Django secret
python -c 'import secrets; print(secrets.token_urlsafe(32))' # PostgreSQL password
```

**Do not set `DATABASE_URL`** in this resource. `backend-dev` intentionally
rejects an external `DATABASE_URL` while `HOOKSTRIDE_API_DEV=1`.
The Compose file supplies `POSTGRES_HOST=postgres` and connects to its own
private PostgreSQL container without exposing database ports.

`DJANGO_DEBUG=0`, `HOOKSTRIDE_API_DEV=1`, Redis connection addresses and
internal database account/name are supplied by Compose, not Coolify.

Optional environment variables for full integration:

- `HOOKSTRIDE_FRONTEND_ORIGIN`: `https://hookstride-dev.quarjoba.workers.dev`
  (preconfigured as the development default in Compose). Needed for Paystack checkout callbacks.
- `RESEND_API_KEY` and `AUTH_EMAIL_FROM`: **test** Resend credentials and
  verified sender address for email one-time codes.
- `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET`: same
  beta-approved Google OAuth client used by the Cloudflare frontend.
- `PAYSTACK_SECRET_KEY`: **test/sandbox** key only, never a live key.
- `HOOKSTRIDE_SUPPORT_EMAIL`: monitored beta support mailbox if desired.

Webhook ingress is off until Squid's network and ACL security checks pass;
RapidAPI stays disabled. Production-style HTTPS redirects remain enabled.

## Squid egress proxy and incoming provider connections

The `backend-dev` Compose stack now includes a **private Squid service**,
`egress-proxy`. It builds `deploy/egress/Dockerfile` on top of Canonical's
Squid 6 image and copies the committed `deploy/egress/squid.conf` policy
**inside the image**. There is **no host bind mount**, public port, DNS name,
separate proxy resource, or additional proxy API key.

**Coolify deployment detail:** do not add `./deploy/egress/squid.conf` as
persistent storage or a volume mount in the Coolify UI. Docker Compose resolves
relative bind-mount sources on the Docker host, while Coolify clones the
repository into temporary build paths. Earlier versions consequently failed
with `not a directory` at `/etc/squid/squid.conf`. A custom Squid image
avoids that path mismatch and survives redeployment.

The required environment value is supplied by the Compose stack itself:

```dotenv
WEBHOOK_EGRESS_PROXY=http://10.240.241.3:3128
```

Do **not** add this value to Cloudflare. Do not create a public DNS record or
expose port 3128 on the VPS. It is an internal Docker service address.

### Network boundaries

- `api`: default network (for Coolify HTTPS routing) + private `backend`
  network, so email/OAuth/payment APIs remain reachable.
- `postgres`, `redis`, `migrate`, `beat`: private `backend` network only.
- `worker`: private `backend` and isolated `egress` networks only; neither
  gives it a direct Internet route.
- `egress-proxy`: `egress` (worker connection) + `default` (public Internet).
  It is **not** connected to the database/Redis network.

The `egress` network uses `10.240.241.0/29` with worker `.2` and Squid `.3`.
If this overlaps an existing Docker/VPS network, change the subnet, both
service IPs and the Squid source/bind ACLs _together_ before deploying.
Coolify sometimes adjusts generated Compose networking; verify the **deployed**
worker has only these internal networks and no unexpected external route.

**Observed deployment failure (2026-11-10):** Coolify attached the worker and
proxy to an additional, externally routed resource network. The service name
then resolved to the proxy's address on that network, while Squid listened
only on `10.240.241.3`. Deliveries failed with `ConnectError`, and the worker
could also bypass the proxy directly. The Compose proxy URL now uses the fixed
egress address to avoid that DNS ambiguity. The extra worker network must still
be removed or prevented by platform configuration; a proxy URL alone does not
restore isolation. Repeat the runtime smoke test after every redeployment.

### Preserve isolation across Coolify redeployments

The staging worker now starts through `deploy/egress/start_worker.py`. It
refuses to start Celery if the kernel reports an IPv4 or IPv6 default route,
or the route tables cannot be read. This prevents a platform-added external
network from silently enabling proxy bypass. It is a startup check; the live
smoke test remains necessary. Production Compose is unchanged.

Coolify's Compose parser can add its resource network even when the source
Compose lists only internal networks. Configure the **staging resource's**
Docker Compose **Custom Start Command** alongside deploying this change. In
the Coolify application UI, open **Configuration → General → Build & deploy**
and find **Custom start command** beside **Custom build command**. Paste the
following command there and save the setting. It belongs in that input, not
the Compose YAML. Save without clicking **Reload compose** or **Deploy** until
the revision containing the hook is ready for promotion:

```sh
docker compose --project-name 00gs9wiwos3abeibyfpx8bvn up -d && sh deploy/egress/enforce_worker_isolation.sh 00gs9wiwos3abeibyfpx8bvn --repair
```

This is the verified staging project name, not a production example. For a
different staging resource, replace both occurrences with its actual Compose
project label. Coolify injects its generated Compose file and environment-file
arguments. Run from the repository root in the deployment helper, which needs
only its existing Docker CLI and POSIX shell. Do not use `up --wait`: the
worker deliberately refuses startup until the extra network is removed.

The hook requires exactly one `worker` with `HOOKSTRIDE_API_DEV=1` and at least
two internal networks. It disconnects only that worker's non-internal
networks, starts it, rechecks topology and runs the egress smoke check.
When an external network is present, it first stops that worker to cancel
its automatic restart loop. Docker removes live endpoints when a container
exits; disconnecting during restart can otherwise fail with "not connected"
even with `--force`. Stop → forced detach → start is tested as one lifecycle.
It never edits volumes or another service. Do not mount the Docker socket
into the API or worker. Without `--repair`, it only inspects and exits nonzero
if an external network remains. A Python equivalent is available for host
diagnostics: `python3 deploy/egress/enforce_worker_isolation.py
--compose-project <staging-project>` (read-only by default).

Validate the custom command in staging and repeat a signed delivery after
each deployment. If the hook fails, leave ingress disabled and repair the
topology; do not remove the startup guard or widen Squid's ACL. The runtime
repair performed on 2026-11-10 passed all smoke checks, but does not itself
configure this persistent Coolify command.

The Squid policy allows **CONNECT to TCP 443 only**, for the worker source IP,
and blocks private, loopback, link-local, multicast, documentation and common
metadata ranges (IPv4 + IPv6). It denies unauthorized clients and caching.
Delivery requests still enforce Hookstride's URL checks and disallow redirects.
Network restrictions and DNS rebinding behavior require live verification;
the presence of a proxy URL alone is not proof of isolation.

### Validate the running proxy before enabling ingress

Deploy the latest `backend-dev` resource first with
`WEBHOOK_INGRESS_ENABLED=0` (its default). Confirm `egress-proxy` is healthy
and that the `api`, `worker` and `beat` services are healthy.

Run these commands inside the correct backend-dev Compose project (or use
Coolify's service terminal):

```bash
docker compose -f docker-compose.api-dev.yml exec -T egress-proxy squid -k parse
docker compose -f docker-compose.api-dev.yml exec -T worker \
  python deploy/egress/smoke_check.py
```

The smoke check requires private destinations to return proxy **403**,
requires a public HTTPS request to succeed, and verifies that direct worker
Internet access fails. Also inspect `docker inspect` for the worker's actual
network memberships after Coolify deployment. **Do not enable ingress when
any of these tests fail.**

### Activate incoming connections

Once proxy/network checks pass and the inbound gateway security review is
accepted, configure **these two values only** on the backend-dev Coolify app:

```dotenv
WEBHOOK_INGRESS_ENABLED=1
WEBHOOK_INGRESS_ENCRYPTION_KEY=<URL-safe base64 of exactly 32 random bytes>
```

Generate an independent key privately on your own Ubuntu machine:

```bash
python3 -c 'import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())'
```

**Do not reuse any production secret or change an existing encryption key
without re-encrypting stored provider secrets.** A missing or invalid key causes
Django to refuse startup when ingress is enabled.

Redeploy `backend-dev` and check `/ready/`, `/status/`, project-level incoming
sources/routes/bindings APIs, then test a signed inbound request to an
externally reachable HTTPS receiver you control. Leave `main` untouched.
The gateway's independent security review and adversarial staging tests
remain prerequisites before any public production rollout (see
`docs/SECURITY_REVIEW_INBOUND.md`).

## API-only routes

With `HOOKSTRIDE_API_DEV=1`, Django selects `config.api_urls` instead
of rendering the old Django marketing/dashboard/templates. This backend offers:

- `GET /health/`: process health
- `GET /ready/`: PostgreSQL and Redis readiness
- `GET /status/`: database, Redis, and Celery pipeline status
- `/control/v1/...`: account login, MFA, projects, keys, billing, team, etc.
- `/api/v1/...`: webhook delivery API
- `/ingest/v1/...`: ingress URLs (enabled only after secure gateway activation)
- `/billing/webhooks/paystack/`: signed Paystack webhook receiver
- `/rapidapi/v1/...`: endpoints disabled by default

`/`, `/app/`, `/docs/`, `/admin/` are **not** served by the dev API.
Their user-facing equivalents belong to the deployed Cloudflare frontend.
All API authentication remains enforced by Django.

## Wire Cloudflare dev frontend to this backend

In the **separate** `hookstride-dev` Cloudflare Worker settings, set
the runtime variables:

```text
HOOKSTRIDE_BACKEND_ORIGIN=https://api-dev.hookstride.com
HOOKSTRIDE_PUBLIC_API_ORIGIN=https://api-dev.hookstride.com
NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN=https://api-dev.hookstride.com
```

The approved beta frontend origin is **`https://hookstride-dev.quarjoba.workers.dev`**. This is **not** a Django `ALLOWED_HOSTS` entry: that setting must contain the backend API hostname (for example, `api-dev.hookstride.com`). The beta frontend communicates with Django through its server-side Next.js API handlers, so ordinary dashboard requests do not require browser CORS allowances.

Replace the example with the actual hostname you add in Coolify.
Do not point these variables at production for beta tests.

In the **`hookstride-dev` Cloudflare Worker**, keep
`HOOKSTRIDE_SESSION_SECRET` (distinct, 32+ random characters) as a
**runtime Secret** and set `HOOKSTRIDE_PUBLIC_SITE_ORIGIN` to
`https://hookstride-dev.quarjoba.workers.dev` as **Text**.
Google sign-in is **disabled on this dev UI Worker**, so no
`GOOGLE_OAUTH_CLIENT_ID` or `GOOGLE_OAUTH_CLIENT_SECRET` bindings
are needed there. Delete stale placeholder Text variables of those names
from the dev Worker's Settings → Variables and Secrets. Do not replace
them with production credentials or disable strict config checks.

Production `main` retains both encrypted Google OAuth bindings and the
working Google login UI. No production auth changes are required.

The frontend calls Django server-to-server via its `/api/...` routes, so
browser CORS access to Django is not required for normal dashboard operation.

Use different email, webhook destinations, payment credentials and users
for the beta environment. Your test events can still send real HTTP requests
to destination URLs, so use receivers you own.

## Verify after deployment

```bash
API_DEV_ORIGIN=https://api-dev.hookstride.com
curl -fsS "$API_DEV_ORIGIN/health/"
curl -fsS "$API_DEV_ORIGIN/ready/"
curl -fsS "$API_DEV_ORIGIN/status/"
curl -I "$API_DEV_ORIGIN/"
curl -I "$API_DEV_ORIGIN/docs/"
```

Expect `health` and `ready` to return 200; `status` returns 200 after
Beat/worker heartbeat is established (otherwise 503). Both the homepage
and Django docs should be 404 in API-only mode.

From the frontend, test email code, MFA, project creation, API keys, webhook
destinations, event delivery/replay, and a Paystack **test-mode** checkout.
Read the logs of the **backend-dev** `api`, `worker`, `beat`,
`postgres`, and `redis` services if a step fails.

Important: the repository's existing `.github/workflows/coolify.yml`
deploys **`main` only** and deliberately does not deploy `backend-dev`.
Configure Git auto-deploy for the new Coolify app's `backend-dev` branch,
or manually deploy within that app. The deployment can be tested without
any modification to the production Coolify resource.


### Go v2 deployment configuration

Do not configure a tenant UUID in the deployment environment. The recurring sync
process discovers projects from the control database only after the Go target
identity and distinct worker, legacy and publisher database roles have been
commissioned. An unbound stack is deliberately idle, not an unrestricted worker.
Keep the target identity, database role credentials, configuration encryption keys
and egress isolation in place. Remove obsolete project ID and static inbound file
variables from Coolify after the corresponding Compose revision has passed CI.
Commercial entitlements, advanced route conditions and payload contracts are
application capabilities, not operator activation switches. Delivery wakeups
are on by default and retain polling fallback. Customer-level alert preferences
and plan permissions remain authoritative. Do not claim fleet readiness based on
an HTTP health response alone; verify a fresh project and real delivery first.

For the staging bootstrap renderer, the configured role names must match the roles actually created:

```env
HOOKSTRIDE_GO_FLEET_WORKER_LOGIN=hookstride_go_fleet_worker
HOOKSTRIDE_GO_FLEET_LEGACY_LOGIN=hookstride_go_fleet_legacy
HOOKSTRIDE_GO_FLEET_PUBLISHER_LOGIN=hookstride_go_fleet_publisher
```

The worker database URL must use the same worker login. Delete obsolete Coolify
advanced-routing, commercial-entitlement and inbound-config-file variables;
these are no longer supplied by the staging manifests. Keep the explicit public
inbound security gate. Never create alternate roles to compensate for a typo.
The dedicated staging API, worker and config-sync entrypoints discard injected
legacy project selectors and file-based inbound configuration before startup.
Normal Go commands retain their existing explicit-project validation. A missing
fleet target still selects idle mode, not automatic ownership transfer.

Before running the recurring fleet commissioning process against a new target,
run the read-only preflight inside the config-sync container:

```sh
python manage.py commission_go_fleet --check \
  --expected-target-id "$HOOKSTRIDE_GO_FLEET_TARGET_ID"
```

The command checks the pinned database identity, installed authority guards,
and three distinct restricted logins even if no workspace exists yet. It does
not prepare project records, reserve quota, freeze admission or transfer
ownership. The recurring commissioning command performs the same preflight
before touching workspace state. A successful preflight is necessary but not
sufficient evidence of completed delivery ownership or end-to-end readiness.
