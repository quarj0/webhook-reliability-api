"""The existing production settings switch to API-only URLs without extra envs."""

import os
import subprocess
import sys

from django.test import SimpleTestCase


class ProductionRoutingTests(SimpleTestCase):
    def test_production_uses_existing_db_settings_and_serves_only_apis(self):
        env = os.environ.copy()
        env.update({
            "PYTHON_DOTENV_DISABLED": "1",
            "DJANGO_DEBUG": "0",
            "DJANGO_SECRET_KEY": "x" * 64,
            "DJANGO_ALLOWED_HOSTS": "api.hookstride.voteeasy.net",
            "DATABASE_URL": (
                "postgresql://hookstride:password@database.example.com/hookstride"
                "?sslmode=require"
            ),
            "HOOKSTRIDE_API_DEV": "0",
        })
        code = """
import django
django.setup()
from django.conf import settings
from django.urls import resolve, Resolver404
assert settings.ROOT_URLCONF == 'config.urls'
assert settings.DATABASES['default']['HOST'] == 'database.example.com'
for url in ('/health/', '/ready/', '/status/', '/api/v1/events/',
            '/control/v1/projects/', '/billing/webhooks/paystack/',
            '/ingest/v1/register-reference/'):
    resolve(url)
for url in ('/', '/docs/', '/app/', '/app/login/', '/admin/'):
    try:
        resolve(url)
    except Resolver404:
        continue
    raise AssertionError('Unexpected legacy Django frontend route: ' + url)
"""
        result = subprocess.run(
            [sys.executable, "-c", code],
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
