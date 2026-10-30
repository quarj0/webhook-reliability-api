"""Verify Django settings support Supabase's complete connection URI safely."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
PROBE = (
    "import json; from config.settings import DATABASES; "
    "print(json.dumps(DATABASES['default'], default=str))"
)


def run_settings_probe(*, probe=PROBE, **overrides):
    env = {
        **os.environ,
        "DJANGO_DEBUG": "0",
        "DJANGO_SECRET_KEY": "x" * 80,
        "DJANGO_ALLOWED_HOSTS": "test.example.com",
        "DATABASE_URL": "",
        **overrides,
    }
    return subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=env,
        check=False,
    )


def test_full_url_parses_percent_encoded_credentials():
    result = run_settings_probe(
        DATABASE_URL=(
            "postgresql://postgres.projectref:p%40ss%3Aword"
            "@example.pooler.supabase.com:5432/postgres?sslmode=require"
        ),
    )
    assert result.returncode == 0, result.stderr
    db = json.loads(result.stdout)
    assert db["ENGINE"] == "django.db.backends.postgresql"
    assert db["HOST"] == "example.pooler.supabase.com"
    assert db["PORT"] == "5432"
    assert db["NAME"] == "postgres"
    assert db["USER"] == "postgres.projectref"
    assert db["PASSWORD"] == "p@ss:word"
    assert db["OPTIONS"]["sslmode"] == "require"
    assert db["CONN_MAX_AGE"] == 0


def test_production_url_defaults_to_tls_required():
    result = run_settings_probe(
        DATABASE_URL="postgres://postgres.projectref:pass@example.org:5432/postgres"
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["OPTIONS"]["sslmode"] == "require"


def test_production_without_database_url_is_rejected():
    result = run_settings_probe(DATABASE_URL="")
    assert result.returncode != 0
    assert "DATABASE_URL is required" in result.stderr


def test_legacy_split_postgres_variables_cannot_bypass_required_url():
    result = run_settings_probe(
        DATABASE_URL="",
        POSTGRES_HOST="fake.example.org",
        POSTGRES_DB="webhooks",
        POSTGRES_USER="legacy",
        POSTGRES_PASSWORD="legacy-password",
    )
    assert result.returncode != 0
    assert "DATABASE_URL is required" in result.stderr


def test_database_url_loads_without_any_split_postgres_settings():
    result = run_settings_probe(
        DATABASE_URL="postgresql://postgres.projectref:pass@example.org/postgres"
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["HOST"] == "example.org"


@pytest.mark.parametrize(
    "bad_url",
    [
        "mysql://user:fake-password@example.org/database",
        "postgresql://user:fake-password@example.org/postgres?sslmode=disable",
        "postgresql://user:fake-password@example.org",
    ],
)
def test_invalid_urls_fail_without_leaking_credentials(bad_url):
    result = run_settings_probe(DATABASE_URL=bad_url)
    assert result.returncode != 0
    assert "ImproperlyConfigured" in result.stderr
    assert "fake-password" not in result.stderr


def test_debug_local_without_database_url_uses_sqlite():
    result = run_settings_probe(DJANGO_DEBUG="1", DATABASE_URL="")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["ENGINE"] == "django.db.backends.sqlite3"

def test_production_defaults_use_internal_redis_and_secure_proxy_settings():
    probe = (
        "import json; from config import settings; print(json.dumps({"
        "'cache': settings.CACHES['default']['LOCATION'],"
        "'broker': settings.CELERY_BROKER_URL,"
        "'backend': settings.CELERY_RESULT_BACKEND,"
        "'redirect': settings.SECURE_SSL_REDIRECT,"
        "'hsts': settings.SECURE_HSTS_SECONDS,"
        "'conn_age': settings.DATABASES['default']['CONN_MAX_AGE'],"
        "'fanout': settings.WEBHOOK_MAX_FANOUT,"
        "'quota': settings.CONTROL_DEFAULT_EVENT_QUOTA"
        "}))"
    )
    result = run_settings_probe(
        DATABASE_URL="postgresql://user:pass@example.org/postgres",
        probe=probe,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data == {
        "cache": "redis://redis:6379/2",
        "broker": "redis://redis:6379/0",
        "backend": "redis://redis:6379/1",
        "redirect": True,
        "hsts": 3600,
        "conn_age": 0,
        "fanout": 25,
        "quota": 1000,
    }


def test_coolify_generated_http_domain_allows_unauthenticated_health_only():
    probe = (
        "import json; from config import settings; print(json.dumps({"
        "'redirect': settings.SECURE_SSL_REDIRECT,"
        "'hsts': settings.SECURE_HSTS_SECONDS,"
        "'cookie_secure': settings.SESSION_COOKIE_SECURE"
        "}))"
    )
    result = run_settings_probe(
        DATABASE_URL="postgresql://user:pass@example.org/postgres",
        DJANGO_ALLOWED_HOSTS="test.198.51.100.20.sslip.io",
        probe=probe,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data == {
        "redirect": False, "hsts": 0, "cookie_secure": True
    }
