"""Widen the validated scoped key constraint without touching existing grant identity."""

from django.db import migrations, models


def restore_sqlite_guard(apps, schema_editor):
    # SQLite rebuilds the API key table on CHECK constraint edits.
    if schema_editor.connection.vendor == "sqlite":
        schema_editor.execute("""
            CREATE TRIGGER IF NOT EXISTS wh_immutable_project_key_grants
            BEFORE UPDATE ON webhooks_apikey
            WHEN NEW.project_id IS NOT OLD.project_id OR
                 NEW.key_hash IS NOT OLD.key_hash OR NEW.prefix IS NOT OLD.prefix OR
                 NEW.scopes IS NOT OLD.scopes
            BEGIN SELECT RAISE(ABORT, 'API key identity and explicit grants are immutable'); END
        """)


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0024_polling_destination_transport")]
    operations = [
        migrations.RunPython(migrations.RunPython.noop, restore_sqlite_guard),
        migrations.RemoveConstraint(
            model_name="apikey", name="wh_api_key_event_scopes_only",
        ),
        migrations.AddConstraint(
            model_name="apikey",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(scopes__isnull=True)
                    | models.Q(scopes=["events:read"])
                    | models.Q(scopes=["events:replay"])
                    | models.Q(scopes=["events:write"])
                    | models.Q(scopes=["metrics:read"])
                    | models.Q(scopes=["events:read", "events:replay"])
                    | models.Q(scopes=["events:read", "events:write"])
                    | models.Q(scopes=["events:read", "metrics:read"])
                    | models.Q(scopes=["events:replay", "events:write"])
                    | models.Q(scopes=["events:replay", "metrics:read"])
                    | models.Q(scopes=["events:write", "metrics:read"])
                    | models.Q(scopes=["events:read", "events:replay", "events:write"])
                    | models.Q(scopes=["events:read", "events:replay", "metrics:read"])
                    | models.Q(scopes=["events:read", "events:write", "metrics:read"])
                    | models.Q(scopes=["events:replay", "events:write", "metrics:read"])
                    | models.Q(scopes=[
                        "events:read", "events:replay", "events:write", "metrics:read",
                    ])
                ),
                name="wh_api_key_event_scopes_only",
            ),
        ),
        migrations.RunPython(restore_sqlite_guard, migrations.RunPython.noop),
    ]
