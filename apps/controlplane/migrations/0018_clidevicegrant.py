"""Server-side device authorization challenges and issued token confinement."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("controlplane", "0017_projectsubscription_security_entitlement_epoch")]

    operations = [
        migrations.AddField(
            model_name="controltoken",
            name="purpose",
            field=models.CharField(max_length=20, blank=True, default="", editable=False),
        ),
        migrations.CreateModel(
            name="CLIDeviceGrant",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("device_digest", models.CharField(editable=False, max_length=64, unique=True)),
                ("user_code_digest", models.CharField(editable=False, max_length=64, unique=True)),
                ("expires_at", models.DateTimeField(db_index=True)),
                ("next_poll_at", models.DateTimeField()),
                ("interval_seconds", models.PositiveSmallIntegerField(default=5)),
                ("workspace_id", models.UUIDField(blank=True, editable=False, null=True)),
                (
                    "inspected_memberships",
                    models.JSONField(blank=True, default=dict, editable=False),
                ),
                ("approved_role", models.CharField(blank=True, max_length=20)),
                ("approved_at", models.DateTimeField(blank=True, null=True)),
                ("denied_at", models.DateTimeField(blank=True, null=True)),
                ("consumed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "inspected_session",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="cli_device_inspections",
                        to="controlplane.controltoken",
                    ),
                ),
                (
                    "membership",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="cli_device_grants",
                        to="controlplane.accountmembership",
                    ),
                ),
                (
                    "token",
                    models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="cli_device_grant",
                        to="controlplane.controltoken",
                    ),
                ),
            ],
        ),
    ]
