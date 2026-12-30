import uuid

import django.db.models.deletion
from django.db import migrations, models


def enable_rls(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute("ALTER TABLE destinations_portalmanagedendpoint ENABLE ROW LEVEL SECURITY")


def disable_rls(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute("ALTER TABLE destinations_portalmanagedendpoint DISABLE ROW LEVEL SECURITY")


class Migration(migrations.Migration):
    dependencies = [
        ("destinations", "0011_destination_secret_challenge"),
    ]

    operations = [
        migrations.AddField(
            model_name="portalsession",
            name="capabilities",
            field=models.JSONField(default=list, db_default=[]),
        ),
        migrations.CreateModel(
            name="PortalManagedEndpoint",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("creation_id", models.UUIDField()),
                ("url_digest", models.CharField(max_length=64)),
                ("route_map", models.JSONField(default=dict)),
                (
                    "owner",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="portal_children",
                        to="webhooks.endpoint",
                    ),
                ),
                (
                    "destination",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="portal_ownership",
                        to="webhooks.endpoint",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("owner", "creation_id"), name="uniq_portal_creation"
                    ),
                ]
            },
        ),
        migrations.RunPython(enable_rls, disable_rls),
    ]
