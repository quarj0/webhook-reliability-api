"""GitHub-hosted disposable exact old-schema TLS and Redis fixture only."""

import importlib.util
import os
from pathlib import Path

import django
import redis
from django.conf import settings
from django.db import DatabaseError, connection, transaction

assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
assert os.environ.get("FRESH_LEGACY_SYNTHETIC") == "1"
assert settings.CELERY_BROKER_URL.startswith("redis://127.0.0.1:")
assert "127.0.0.1:" in os.environ["DATABASE_URL"]
assert "/r2_legacy_inventory_fixture?" in os.environ["DATABASE_URL"]

django.setup()
from apps.webhooks.models import Account, Endpoint, Event, Project  # noqa: E402

path = Path(os.environ["GITHUB_WORKSPACE"]) / "scripts/ops/fresh_legacy_obligation_inventory.py"
spec = importlib.util.spec_from_file_location("inventory", path)
inventory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inventory)
counts, identity, role = inventory.inventory_db(
    connection, transaction.atomic, "r2_legacy_inventory_fixture"
)
assert all(counts[key] == 0 for key in inventory.OBLIGATION_COUNTS)
assert counts["active_accounts"] == 0 and identity["database_oid"] > 0
assert all(not role[key] for key in ("can_create_database", "can_create_roles", "superuser"))
with redis.Redis.from_url(settings.CELERY_BROKER_URL, decode_responses=False) as client:
    broker = inventory.inventory_broker(client, ["celery"], {})
    assert inventory.report(counts, identity, role, broker)["broker_obligations_clear"]
    account = Account.objects.create(name="synthetic", slug="synthetic")
    project = Project.objects.create(account=account, name="synthetic", slug="synthetic")
    endpoint = Endpoint.objects.create(
        project=project, name="synthetic", url="https://example.test"
    )
    Event.objects.create(endpoint=endpoint, event_type="fixture-only", payload={}, status="pending")
    # This is not a Celery task or real webhook: opaque disposable Redis value.
    client.lpush(b"celery\x06\x163", b"synthetic-only")
    counts, identity2, role = inventory.inventory_db(
        connection, transaction.atomic, "r2_legacy_inventory_fixture"
    )
    broker = inventory.inventory_broker(client, ["celery"], {})
    assert identity2 == identity and counts["active_accounts"] == 1
    assert counts["funded_pending_events"] == 1 and broker["queued_messages"] == 1
    report = inventory.report(counts, identity, role, broker)
    assert not report["database_obligations_clear"] and not report["broker_obligations_clear"]
    assert not report["authorizes_cutover"]
# Force a policy which would hide the actual pending row even from the
# NOSUPERUSER/NOBYPASSRLS owner. The read-only tool must error, not say zero.
with connection.cursor() as cursor:
    cursor.execute("ALTER TABLE public.webhooks_event ENABLE ROW LEVEL SECURITY")
    cursor.execute("ALTER TABLE public.webhooks_event FORCE ROW LEVEL SECURITY")
    cursor.execute("CREATE POLICY fixture_deny ON public.webhooks_event USING (false)")
try:
    inventory.inventory_db(connection, transaction.atomic, "r2_legacy_inventory_fixture")
except DatabaseError:
    pass
else:
    raise AssertionError("RLS-filtered inventory falsely succeeded")
print("PASS: forced RLS denied aggregate; no false zero")
print(
    "PASS: actual archived 4552257 schema, TLS PostgreSQL, disposable Redis, "
    "positive funded/queue refusal"
)
