"""Seed historical delivery data only for the disposable browser fixture."""

import os
import sys
from pathlib import Path

import django

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
if os.getenv("DJANGO_DEBUG") != "1" or os.getenv("HOOKSTRIDE_E2E_MODE") != "1":
    raise RuntimeError("Historical fixture requires debug-only E2E mode.")
django.setup()

from django.db import connection  # noqa: E402

from apps.webhooks.models import Endpoint, Event  # noqa: E402

if connection.vendor != "sqlite":
    raise RuntimeError("Historical fixture requires disposable SQLite.")

endpoint = Endpoint.objects.get(
    pk=sys.argv[2],
    project_id=sys.argv[1],
    name="CI Receiver",
    url="https://receiver.example.test/webhook",
    project__account__name="Integration Workspace",
)
# No intake, queue publication, or network access. This represents an
# existing historical record for exercising the real history read path.
Event.objects.get_or_create(
    endpoint=endpoint,
    idempotency_key="ci-historical-delivery",
    defaults={
        "event_type": "ci.historical.delivery",
        "payload": {"fixture": True},
        "status": Event.Status.FAILED,
    },
)
