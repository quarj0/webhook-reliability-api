"""Isolation and routing checks for Coolify's API-only backend-dev stack."""

import os
import subprocess
import sys
from pathlib import Path
from unittest import TestCase

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.urls import Resolver404, resolve


class APIOnlyRouteTests(SimpleTestCase):
    @override_settings(ROOT_URLCONF="config.api_urls")
    def test_api_routes_are_available_without_the_django_site(self):
        for uri in (
            "/health/",
            "/ready/",
            "/status/",
            "/api/v1/events/",
            "/control/v1/auth/email/start/",
            "/control/v1/projects/",
            "/billing/webhooks/paystack/",
        ):
            with self.subTest(uri=uri):
                self.assertIsNotNone(resolve(uri))

        for uri in ("/", "/docs/", "/app/", "/app/login/", "/admin/"):
            with self.subTest(uri=uri), self.assertRaises(Resolver404):
                resolve(uri)


class DockerPostgresIsolationTests(TestCase):
    def _settings_import(self, *, check_forwarding=False, **changes):
        env = os.environ.copy()
        env.update(
            {
                "PYTHON_DOTENV_DISABLED": "1",
                "HOOKSTRIDE_API_DEV": "1",
                "DJANGO_DEBUG": "0",
                "DJANGO_SECRET_KEY": "x" * 64,
                "DJANGO_ALLOWED_HOSTS": "api-dev.hookstride.com",
                "POSTGRES_HOST": "postgres",
                "POSTGRES_PASSWORD": "a-secure-docker-only-testing-secret",
                "POSTGRES_CONN_MAX_AGE": "60",
                "DATABASE_URL": "",
            }
        )
        env.update(changes)
        return subprocess.run(
            [
                sys.executable,
                "-c",
                "from django.conf import settings; "
                "db=settings.DATABASES['default']; "
                "assert settings.ROOT_URLCONF == 'config.api_urls'; "
                "assert db['HOST']=='postgres'; "
                "assert db['NAME']=='hookstride_dev'; "
                "assert db['OPTIONS']['sslmode']=='disable'; "
                "assert settings.SECURE_SSL_REDIRECT; "
                + ("assert settings.WEBHOOK_LOCAL_FORWARDING_ENABLED; "
                   "assert not settings.WEBHOOK_INGRESS_ENABLED; " if check_forwarding else "")
                + "print('api-dev isolated')",
            ],
            env=env,
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )

    def test_docker_database_is_private_and_https_is_enabled(self):
        result = self._settings_import()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "api-dev isolated")

    def test_external_database_url_is_rejected(self):
        result = self._settings_import(
            DATABASE_URL="postgresql://user:password@prod.example.com/mydb"
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot use DATABASE_URL", result.stderr)
        self.assertNotIn("prod.example.com", result.stderr)

    def test_non_docker_postgres_host_is_rejected(self):
        result = self._settings_import(POSTGRES_HOST="prod.example.com")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("private Compose postgres service", result.stderr)

    def test_missing_or_weak_postgres_password_is_rejected(self):
        for secret in ("", "weak"):
            with self.subTest(secret_length=len(secret)):
                result = self._settings_import(POSTGRES_PASSWORD=secret)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("at least 16 characters", result.stderr)

    def test_local_forwarding_uses_automatic_availability_and_ingress_fence(self):
        root = Path(__file__).resolve().parents[1]
        self.assertTrue(settings.WEBHOOK_LOCAL_FORWARDING_ENABLED)
        for filename in (
            "docker-compose.api-dev.yml",
            "docker-compose.coolify.staging.yml",
            "docker-compose.coolify.staging.registry.yml",
            "docker-compose.coolify.yml",
        ):
            with self.subTest(filename=filename):
                self.assertNotIn("WEBHOOK_LOCAL_FORWARDING_ENABLED", (root / filename).read_text())
        result = self._settings_import(
            check_forwarding=True,
            WEBHOOK_LOCAL_FORWARDING_ENABLED="0",
            WEBHOOK_INGRESS_ENCRYPTION_KEY="",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "api-dev isolated")
