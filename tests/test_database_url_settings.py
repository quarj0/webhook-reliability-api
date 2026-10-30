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


def run_settings_probe(**overrides):
    env = {
        **os.environ,
        "DJANGO_DEBUG": "0",
        "DJANGO_SECRET_KEY": "x" * 80,
        "DJANGO_ALLOWED_HOSTS": "test.example.com",
        "CACHE_URL": "redis://localhost:6379/2",
        "CELERY_BROKER_URL": "redis://localhost:6379/0",
        "CELERY_RESULT_BACKEND": "redis://localhost:6379/1",
        "DATABASE_URL": "",
        **overrides,
    }
    return subprocess.run(
        [sys.executable, "-c", PROBE],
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


def test_split_legacy_postgres_variables_are_not_required():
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
