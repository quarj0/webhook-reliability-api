"""Exercise both previously applied migration histories in disposable databases."""
import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize("existing_leaf", [
    "0009_delivery_attempt_timing",
    "0011_usagemonthly_go_events_ingested",
])
def test_webhook_migration_histories_converge(tmp_path, existing_leaf):
    database = tmp_path / "migration.sqlite3"
    script = """
import os
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
django.setup()

from django.conf import settings
from django.db import connections
from django.db.migrations.executor import MigrationExecutor

# Replace the settings before a connection is opened. The subprocess owns this
# temporary SQLite file and must never touch a real database.
connection = connections["default"]
assert connection.vendor == "sqlite"
connection.settings_dict["NAME"] = sys.argv[1]
assert connection.settings_dict["NAME"].endswith("migration.sqlite3")
target = ("webhooks", sys.argv[2])
executor = MigrationExecutor(connection)
executor.migrate([target])
state = executor.loader.project_state([target])
Account = state.apps.get_model("webhooks", "Account")
Project = state.apps.get_model("webhooks", "Project")
Endpoint = state.apps.get_model("webhooks", "Endpoint")
Event = state.apps.get_model("webhooks", "Event")
Attempt = state.apps.get_model("webhooks", "DeliveryAttempt")
account = Account.objects.create(name="Migration fixture", slug="migration-fixture")
project = Project.objects.create(account=account, name="Fixture", slug="fixture")
endpoint = Endpoint.objects.create(project=project, name="Fixture", url="https://example.test/")
event = Event.objects.create(endpoint=endpoint, event_type="fixture", payload={})
attempt = Attempt.objects.create(
    event=event, attempt_number=1, internal_pre_dispatch_ms=17, receiver_response_ms=29,
)
executor = MigrationExecutor(connection)
leaf = ("webhooks", "0012_reconcile_delivery_timing_histories")
executor.migrate([leaf])
state = executor.loader.project_state([leaf])
Attempt = state.apps.get_model("webhooks", "DeliveryAttempt")
row = Attempt.objects.get(pk=attempt.pk)
assert (row.internal_pre_dispatch_ms, row.receiver_response_ms) == (17, 29)
Event = state.apps.get_model("webhooks", "Event")
assert Event.objects.get(pk=event.pk).delivery_publish_after is None
with connection.cursor() as cursor:
    names = [
        c.name for c in connection.introspection.get_table_description(
            cursor, Attempt._meta.db_table
        )
    ]
assert names.count("internal_pre_dispatch_ms") == 1
assert names.count("receiver_response_ms") == 1
"""
    env = os.environ.copy()
    env.update({
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "DJANGO_DEBUG": "1",
        "DATABASE_URL": "",
        "HOOKSTRIDE_API_DEV": "0",
        "PYTHON_DOTENV_DISABLED": "1",
    })
    completed = subprocess.run(
        [sys.executable, "-c", script, str(database), existing_leaf],
        env=env, capture_output=True, text=True, timeout=90,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
