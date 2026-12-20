# Phase 2: Commercial control plane

This phase adds the customer-facing backend required to operate the webhook delivery engine as a commercial API without coupling the delivery core to a single billing provider.

## Included

- Customer registration and login with revocable hashed control-plane tokens.
- Account memberships with owner/admin/developer/viewer roles.
- Project creation and project-scoped usage/subscription views.
- Project API-key issuance and revocation.
- Provider-neutral project subscription records and subscription audit events.
- Production Docker Compose topology using Neon pooled PostgreSQL, Redis, Gunicorn, Celery Beat, and Celery gevent workers.
- Delivery workers configured for 100 greenlets with prefetch multiplier 1.
- Database connections explicitly released before outbound webhook waits so greenlets do not retain idle Neon connections.

## Control-plane API

Base path: `/control/v1/`

- `POST auth/register/`
- `POST auth/login/`
- `POST auth/logout/`
- `GET me/`
- `GET|POST projects/`
- `GET projects/{project_id}/`
- `GET projects/{project_id}/usage/`
- `GET projects/{project_id}/subscription/`
- `GET|POST projects/{project_id}/api-keys/`
- `DELETE projects/{project_id}/api-keys/{key_id}/`

Control-plane access tokens use the `whrctl_...` prefix and are only returned once when issued.

The internal commercial models deliberately keep provider identifiers and metadata separate from the webhook delivery models, so a direct billing provider can be added later without rewriting the delivery engine.

## Production worker and Neon behavior

The production worker command is:

```bash
celery -A config worker -P gevent -c 100 --prefetch-multiplier 1 -l info
```

The production environment should use Neon's pooled hostname and `POSTGRES_SSLMODE=require`. The API can use a modest persistent connection age, but worker and Beat containers override `POSTGRES_CONN_MAX_AGE=0`. In addition, the delivery task closes its database connection immediately after claiming the delivery lease and before waiting on the remote webhook HTTP request.

This keeps the concurrency budget focused on network I/O rather than on idle database sessions.
