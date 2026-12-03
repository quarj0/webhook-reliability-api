"""Database configuration and Compose compatibility placeholders."""

import os
import re
import subprocess
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from config.db_url import parse_postgres_url


class DatabaseUrlTests(SimpleTestCase):
    def test_neon_url_decodes_credentials_and_tls_options(self):
        db = parse_postgres_url(
            "postgresql://my_user:p%40ss%3Aword@ep-example.neon.tech:5432/"
            "neondb?sslmode=require&channel_binding=require",
            conn_max_age=0,
            require_ssl=True,
        )
        self.assertEqual(db["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(db["NAME"], "neondb")
        self.assertEqual(db["HOST"], "ep-example.neon.tech")
        self.assertEqual(db["USER"], "my_user")
        self.assertEqual(db["PASSWORD"], "p@ss:word")
        self.assertEqual(db["PORT"], 5432)
        self.assertEqual(db["CONN_MAX_AGE"], 0)
        self.assertEqual(
            db["OPTIONS"],
            {
                "sslmode": "require",
                "channel_binding": "require",
            },
        )

    def test_postgres_alias_defaults_to_tls_in_production(self):
        db = parse_postgres_url(
            "postgres://user:secret@db.example.com/mydb", require_ssl=True
        )
        self.assertEqual(db["PORT"], 5432)
        self.assertEqual(db["OPTIONS"]["sslmode"], "require")

    def test_invalid_database_urls_fail_without_exposing_credentials(self):
        for url in (
            "sqlite:///tmp/db.sqlite3",
            "mysql://user:secret@localhost/db",
            "postgresql://user:secret@/db",
            "postgresql://user:secret@localhost",
            "postgresql://user:secret@localhost:abc/mydb",
            "postgresql://user:secret@localhost/db?sslmode=disable",
            "postgresql://user:secret@localhost/db?sslmode=require&sslmode=disable",
        ):
            with self.subTest(url=url.split(":")[0]):
                with self.assertRaises(ImproperlyConfigured) as caught:
                    parse_postgres_url(url, require_ssl=True)
                self.assertNotIn("secret", str(caught.exception))

    def test_coolify_compose_keeps_existing_required_placeholders(self):
        compose = (
            Path(__file__).resolve().parent.parent / "docker-compose.coolify.yml"
        ).read_text()
        placeholders = set(re.findall(r"\$\{([^}]+)\}", compose))
        required = {item for item in placeholders if item.endswith(":?")}
        self.assertEqual(
            required,
            {"DATABASE_URL:?", "DJANGO_ALLOWED_HOSTS:?", "DJANGO_SECRET_KEY:?"},
        )
        # Signing-key material is checked by Django at runtime, so a compatible
        # fleet can be upgraded before the explicit encryption cutover.
        self.assertEqual(
            placeholders - required,
            {
                "WEBHOOK_MAX_ATTEMPTS:-6",
                "RESEND_API_KEY:-",
                "AUTH_EMAIL_FROM:-",
                "HOOKSTRIDE_SUPPORT_EMAIL:-",
                "SUPPORT_EMAIL_FROM:-",
                "SUPPORT_NOTIFICATION_EMAIL:-",
                "SUPPORT_AI_API_KEY:-",
                "SUPPORT_AI_MODEL:-gpt-4.1-mini",
                "SUPPORT_AI_BASE_URL:-https://api.openai.com/v1",
                "HOOKSTRIDE_FRONTEND_ORIGIN:-https://hookstride.com",
                "GOOGLE_OAUTH_CLIENT_ID:-",
                "GOOGLE_OAUTH_CLIENT_SECRET:-",
                "PAYSTACK_SECRET_KEY:-",
                "PAYSTACK_WEBHOOK_SECRET:-",
                "PAYSTACK_RENEWAL_ENCRYPTION_KEY:-",
                "BILLING_PLANS_JSON:-",
                "CONTROL_DEFAULT_EVENT_QUOTA:-",
                "HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED:-0",
                # The existing Ops desk stays unavailable until Access is configured.
                "HOOKSTRIDE_OPS_ACCESS_ISSUER:-",
                "HOOKSTRIDE_OPS_ACCESS_AUD:-",
                "HOOKSTRIDE_OPS_OPERATOR_EMAILS:-",
                "HOOKSTRIDE_OPS_TEST_WORKSPACE_IDS:-",
                "HOOKSTRIDE_ACCOUNT_ERASURE_ENABLED:-0",
                "HOOKSTRIDE_ACCOUNT_ERASURE_JOURNAL_DSN:-",
                "HOOKSTRIDE_ACCOUNT_ERASURE_JOURNAL_KEY:-",
                "HOOKSTRIDE_ACCOUNT_ERASURE_JOURNAL_ID:-",
                "HOOKSTRIDE_ACCOUNT_ERASURE_GO_DATABASE_URL:-",
                "HOOKSTRIDE_ACCOUNT_ERASURE_FINANCIAL_RETENTION_DAYS:-0",
                "WEBHOOK_INGRESS_ENABLED:-0",
                "WEBHOOK_INGRESS_ENCRYPTION_KEY:-",
                "TRUSTED_PROXY_CIDRS:-",
                "WEBHOOK_SIGNING_KEYS:-",
                "WEBHOOK_SIGNING_ACTIVE_KEY_ID:-k1",
                "WEBHOOK_SIGNING_WRITE_MODE:-encrypted",
                "WEBHOOK_SIGNING_ALLOW_PLAINTEXT:-1",
            },
        )
        # The redirect policy belongs to Django settings, not Compose.
        self.assertNotIn("HOOKSTRIDE_RENEWAL_SANDBOX", compose)
        self.assertIn(
            'PAYSTACK_RENEWAL_ENCRYPTION_KEY: "${PAYSTACK_RENEWAL_ENCRYPTION_KEY:-}"',
            compose,
        )
        self.assertNotIn("DJANGO_SECURE_SSL_REDIRECT:", compose)
        self.assertIn('DJANGO_DEBUG: "0"', compose)
        self.assertIn(
            'WEBHOOK_INGRESS_ENABLED: "${WEBHOOK_INGRESS_ENABLED:-0}"', compose
        )
        self.assertIn('WEBHOOK_EGRESS_PROXY: "http://10.240.242.3:3128"', compose)

    def test_production_settings_use_only_three_coolify_variables(self):
        env = os.environ.copy()
        env.update(
            {
                "DATABASE_URL": "postgresql://user:test-password@db.example.com/app_db",
                "DJANGO_ALLOWED_HOSTS": "api.example.com",
                "DJANGO_SECRET_KEY": "S" * 64,
                "DJANGO_DEBUG": "0",
                "WEBHOOK_INGRESS_ENABLED": "0",
                "CACHE_URL": "",
                "CELERY_BROKER_URL": "",
                "CELERY_RESULT_BACKEND": "",
            }
        )
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from config import settings as s; "
                "assert s.DATABASES['default']['ENGINE'] == "
                "'django.db.backends.postgresql'; "
                "assert s.DATABASES['default']['NAME'] == 'app_db'; "
                "assert s.DATABASES['default']['OPTIONS']['sslmode'] == 'require'; "
                "assert s.CACHES['default']['LOCATION'] == 'redis://redis:6379/2'; "
                "assert s.CELERY_BROKER_URL == 'redis://redis:6379/0'; "
                "assert s.CELERY_RESULT_BACKEND == 'redis://redis:6379/1'; "
                "assert s.DEBUG is False",
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
