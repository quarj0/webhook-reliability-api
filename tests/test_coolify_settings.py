"""Regression coverage for empty optional environment values from Coolify."""

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured

from config.settings import (
    env_bool,
    env_optional_bool,
    env_optional_float,
    env_optional_int,
    env_optional_text,
)


class OptionalEnvironmentTests(unittest.TestCase):
    def test_idle_mode_aligns_all_frequent_database_maintenance(self):
        environment = os.environ.copy()
        environment.update({"WEBHOOK_DATABASE_IDLE_MODE": "1", "DJANGO_DEBUG": "1"})
        code = (
            "from config import settings as s; from celery.schedules import crontab; "
            "assert s.WEBHOOK_DATABASE_IDLE_MODE; "
            "names = ['reconcile-webhook-delivery-queue', 'deliver-support-notifications', "
            "'deliver-opted-in-failure-alerts', 'reconcile-opted-in-failure-alerts', "
            "'observe-configured-incident-rules']; "
            "assert all(isinstance(s.CELERY_BEAT_SCHEDULE[n]['schedule'], crontab) "
            "and s.CELERY_BEAT_SCHEDULE[n]['schedule'].minute == {0,30} for n in names); "
            "assert s.CELERY_BEAT_SCHEDULE['verify-delivery-worker-heartbeat']['schedule']==60"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            env=environment,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    @patch.dict(os.environ, {"WEBHOOK_MAX_ATTEMPTS": ""})
    def test_blank_integer_uses_default(self):
        self.assertEqual(env_optional_int("WEBHOOK_MAX_ATTEMPTS", 6), 6)

    @patch.dict(os.environ, {"WEBHOOK_MAX_ATTEMPTS": "  "})
    def test_whitespace_integer_uses_default(self):
        self.assertEqual(env_optional_int("WEBHOOK_MAX_ATTEMPTS", 6), 6)

    @patch.dict(os.environ, {"WEBHOOK_MAX_ATTEMPTS": "8"})
    def test_explicit_integer_is_respected(self):
        self.assertEqual(env_optional_int("WEBHOOK_MAX_ATTEMPTS", 6), 8)

    @patch.dict(os.environ, {"WEBHOOK_MAX_ATTEMPTS": "six"})
    def test_invalid_integer_is_not_silently_defaulted(self):
        with self.assertRaises(ImproperlyConfigured):
            env_optional_int("WEBHOOK_MAX_ATTEMPTS", 6)

    @patch.dict(os.environ, {"WEBHOOK_REQUEST_TIMEOUT_SECONDS": ""})
    def test_blank_float_uses_default(self):
        self.assertEqual(
            env_optional_float("WEBHOOK_REQUEST_TIMEOUT_SECONDS", 10.0), 10
        )

    @patch.dict(os.environ, {"WEBHOOK_REQUEST_TIMEOUT_SECONDS": "NaN"})
    def test_nonfinite_float_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            env_optional_float("WEBHOOK_REQUEST_TIMEOUT_SECONDS", 10.0)

    @patch.dict(os.environ, {"WEBHOOK_INGRESS_ENABLED": ""})
    def test_blank_optional_boolean_uses_default(self):
        self.assertFalse(env_optional_bool("WEBHOOK_INGRESS_ENABLED", False))

    @patch.dict(os.environ, {"DJANGO_DEBUG": ""})
    def test_blank_debug_flag_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            env_bool("DJANGO_DEBUG", True)

    @patch.dict(os.environ, {"DJANGO_SECURE_SSL_REDIRECT": ""})
    def test_blank_security_flag_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            env_bool("DJANGO_SECURE_SSL_REDIRECT", False)

    def test_blank_debug_flag_fails_during_real_settings_import(self):
        environment = os.environ.copy()
        environment.update(
            {
                "DJANGO_DEBUG": "",
                "DJANGO_ALLOWED_HOSTS": "example.com",
                "DJANGO_SECRET_KEY": "x" * 64,
                "DATABASE_URL": (
                    "postgresql://user:password@db.example.com/webhooks"
                    "?sslmode=require"
                ),
            }
        )
        result = subprocess.run(
            [sys.executable, "-c", "from config import settings"],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DJANGO_DEBUG must be a boolean value", result.stderr)

    def test_production_compose_does_not_force_disable_incoming_webhooks(self):
        compose = (
            Path(__file__).resolve().parents[1] / "docker-compose.coolify.yml"
        ).read_text()
        self.assertIn(
            'WEBHOOK_INGRESS_ENABLED: "${WEBHOOK_INGRESS_ENABLED:-0}"', compose
        )
        self.assertIn(
            'WEBHOOK_INGRESS_ENCRYPTION_KEY: "${WEBHOOK_INGRESS_ENCRYPTION_KEY:-}"',
            compose,
        )
        self.assertIn('WEBHOOK_EGRESS_PROXY: "http://10.240.242.3:3128"', compose)
        self.assertIn('WEBHOOK_EGRESS_LEGACY_DESTINATIONS: "1"', compose)
        self.assertIn("dockerfile: deploy/egress/Dockerfile.production", compose)
        self.assertIn("internal: true", compose)
        self.assertIn("ipv4_address: 10.240.242.2", compose)
        # Production still uses the configured external DB and existing Redis volume.
        self.assertIn("DATABASE_URL: ${DATABASE_URL:?}", compose)
        self.assertIn("redis_data:", compose)
        self.assertNotIn("\n  postgres:\n", compose)

    def test_production_redis_uses_unique_alias_on_both_private_networks(self):
        import yaml

        compose = yaml.safe_load(
            (Path(__file__).resolve().parents[1] / "docker-compose.coolify.yml").read_text()
        )
        services = compose["services"]
        alias = "hookstride-production-redis"
        for name in ("api", "worker", "beat", "delivery-recovery", "migrate"):
            with self.subTest(service=name):
                env = services[name]["environment"]
                self.assertEqual(env["CELERY_BROKER_URL"], f"redis://{alias}:6379/0")
                self.assertEqual(env["CELERY_RESULT_BACKEND"], f"redis://{alias}:6379/1")
                self.assertEqual(env["CACHE_URL"], f"redis://{alias}:6379/2")
        for network in ("default", "backend"):
            self.assertIn(alias, services["redis"]["networks"][network]["aliases"])
        self.assertEqual(set(services["redis"]["networks"]), {"default", "backend"})
        self.assertEqual(services["redis"]["volumes"], ["redis_data:/data"])
        self.assertEqual(set(services["worker"]["networks"]), {"backend", "egress"})
        self.assertNotIn("ports", services["redis"])

    @patch.dict(os.environ, {"WEBHOOK_API_RATE": ""})
    def test_blank_throttle_uses_default(self):
        self.assertEqual(env_optional_text("WEBHOOK_API_RATE", "600/min"), "600/min")

    def test_ssl_redirect_defaults_to_https_for_production_hosts(self):
        for hosts, expected_redirect in (
            ("hookstride.com", True),
            ("api.example.com", True),
            ("hookstride.com,api.example.com", True),
        ):
            with self.subTest(hosts=hosts):
                environment = os.environ.copy()
                environment.pop("DJANGO_SECURE_SSL_REDIRECT", None)
                environment.update(
                    {
                        "PYTHON_DOTENV_DISABLED": "1",
                        "DJANGO_DEBUG": "0",
                        "DJANGO_ALLOWED_HOSTS": hosts,
                        "DJANGO_SECRET_KEY": "x" * 64,
                        "DATABASE_URL": (
                            "postgresql://user:password@db.example.com/webhooks"
                            "?sslmode=require"
                        ),
                    }
                )
                result = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        "from config.settings import SECURE_SSL_REDIRECT; "
                        "print(int(SECURE_SSL_REDIRECT))",
                    ],
                    env=environment,
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=20,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), str(int(expected_redirect)))

    def test_explicit_secure_redirect_override_remains_supported(self):
        environment = os.environ.copy()
        environment.update(
            {
                "PYTHON_DOTENV_DISABLED": "1",
                "DJANGO_DEBUG": "0",
                "DJANGO_ALLOWED_HOSTS": "hookstride.com",
                "DJANGO_SECRET_KEY": "x" * 64,
                "DATABASE_URL": (
                    "postgresql://user:password@db.example.com/webhooks"
                    "?sslmode=require"
                ),
                "DJANGO_SECURE_SSL_REDIRECT": "1",
            }
        )
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from config.settings import SECURE_SSL_REDIRECT; "
                "assert SECURE_SSL_REDIRECT is True",
            ],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_nonsecret_security_defaults_come_from_django_settings(self):
        environment = os.environ.copy()
        for name in (
            "DJANGO_TRUST_PROXY_SSL_HEADER",
            "DJANGO_SECURE_SSL_REDIRECT",
            "DJANGO_SESSION_COOKIE_SECURE",
            "DJANGO_CSRF_COOKIE_SECURE",
            "DJANGO_SECURE_HSTS_SECONDS",
            "DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS",
            "DJANGO_SECURE_HSTS_PRELOAD",
        ):
            environment.pop(name, None)
        environment.update(
            {
                "PYTHON_DOTENV_DISABLED": "1",
                "DJANGO_DEBUG": "0",
                "DJANGO_ALLOWED_HOSTS": "hookstride.com",
                "DJANGO_SECRET_KEY": "x" * 64,
                "DATABASE_URL": (
                    "postgresql://user:password@db.example.com/webhooks"
                    "?sslmode=require"
                ),
            }
        )
        code = (
            "from config import settings as s; "
            "assert s.SECURE_PROXY_SSL_HEADER == "
            "('HTTP_X_FORWARDED_PROTO', 'https'); "
            "assert s.SECURE_SSL_REDIRECT; "
            "assert s.SESSION_COOKIE_SECURE; "
            "assert s.CSRF_COOKIE_SECURE; "
            "assert s.SECURE_HSTS_SECONDS == 3600; "
            "assert not s.SECURE_HSTS_INCLUDE_SUBDOMAINS; "
            "assert not s.SECURE_HSTS_PRELOAD"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_production_settings_import_with_blank_optional_values(self):
        environment = os.environ.copy()
        environment.update(
            {
                "DJANGO_DEBUG": "0",
                "DJANGO_ALLOWED_HOSTS": "example.com",
                "DJANGO_SECRET_KEY": "x" * 64,
                "DATABASE_URL": "postgresql://user:password@db.example.com/webhooks?sslmode=require",
                "WEBHOOK_MAX_ATTEMPTS": "",
                "WEBHOOK_REQUEST_TIMEOUT_SECONDS": " ",
                "WEBHOOK_RECONCILE_INTERVAL_SECONDS": "",
                "CELERY_WORKER_PREFETCH_MULTIPLIER": "",
                "CONTROL_TOKEN_TTL_HOURS": "",
                "WEBHOOK_API_RATE": "",
                "WEBHOOK_INGRESS_ENABLED": "0",
                "HOOKSTRIDE_GO_TERMINAL_ALERTS_ENABLED": "",
                "HOOKSTRIDE_GO_RECOVERY_ALERTS_ENABLED": " ",
            }
        )
        script = (
            "from config import settings; "
            "assert settings.GO_TERMINAL_ALERTS_ENABLED; "
            "assert settings.GO_RECOVERY_ALERTS_ENABLED; "
            "assert settings.WEBHOOK_MAX_ATTEMPTS == 6; "
            "assert settings.WEBHOOK_REQUEST_TIMEOUT_SECONDS == 10; "
            "assert settings.WEBHOOK_RECONCILE_INTERVAL_SECONDS == 60; "
            "assert settings.CELERY_WORKER_PREFETCH_MULTIPLIER == 1; "
            "assert settings.CONTROL_TOKEN_TTL_HOURS == 720; "
            "assert settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']['project'] == '600/min'"
        )
        result = subprocess.run(
            [sys.executable, "-c", script],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
