"""Retain the legacy token purpose default across mixed runtime versions."""

from importlib import import_module

from django.db import migrations, models

FENCES = "apps.controlplane.migrations.0019_cli_device_revocation_fence"


def sqlite_remove_fences(apps, schema_editor):
    # SQLite rebuilds the token table for this AlterField. Its existing
    # dependent triggers must be absent during the atomic table rebuild.
    # PostgreSQL changes only the column default; those fences stay intact.
    if schema_editor.connection.vendor == "sqlite":
        import_module(FENCES).remove_fences(apps, schema_editor)


def sqlite_install_fences(apps, schema_editor):
    if schema_editor.connection.vendor == "sqlite":
        import_module(FENCES).install_fences(apps, schema_editor)


class Migration(migrations.Migration):
    dependencies = [("controlplane", "0019_cli_device_revocation_fence")]

    operations = [
        migrations.RunPython(sqlite_remove_fences, sqlite_install_fences),
        migrations.AlterField(
            model_name="controltoken",
            name="purpose",
            field=models.CharField(
                max_length=20, blank=True, default="", db_default="", editable=False,
            ),
        ),
        migrations.RunPython(sqlite_install_fences, sqlite_remove_fences),
    ]
