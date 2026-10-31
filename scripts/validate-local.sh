#!/usr/bin/env bash
# Local-only validation: force a disposable SQLite test database even when
# the developer has a Postgres DATABASE_URL/Neon host in their shell/.env.
set -euo pipefail

export DJANGO_DEBUG=1
export DJANGO_SECRET_KEY="temporary-local-validation-secret-not-for-production"
export DJANGO_ALLOWED_HOSTS="localhost,127.0.0.1,testserver"
export DATABASE_URL=""
export POSTGRES_HOST=""
export CACHE_URL=""
export DJANGO_TRUST_PROXY_SSL_HEADER=0
export DJANGO_SECURE_SSL_REDIRECT=0

uv lock --check
uv sync --frozen --all-groups
uv run python manage.py check
uv run python manage.py makemigrations --check --dry-run
uv run python manage.py spectacular --file /tmp/webhook-reliability-schema.yml --validate --fail-on-warn
uv run ruff check .
uv run python manage.py collectstatic --settings=config.static_build_settings --noinput
uv run pytest

echo "Local checks passed with a disposable test database."
echo "Use a separate staging deployment to verify broker, Neon, signatures and delivery."
