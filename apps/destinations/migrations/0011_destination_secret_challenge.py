"""Single-use scoped destination secret step-up authority."""
import uuid

import django.db.models.deletion
from django.db import migrations, models


def restrict_nonowner_access(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute(
            "ALTER TABLE destinations_destinationsecretchallenge ENABLE ROW LEVEL SECURITY",
        )


def restore_nonowner_access(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute(
            "ALTER TABLE destinations_destinationsecretchallenge DISABLE ROW LEVEL SECURITY",
        )


class Migration(migrations.Migration):
    dependencies = [
        ("destinations", "0010_testing_studio_draft"),
        ("controlplane", "0021_clidevice_legacy_writer_default"),
    ]
    operations = [
        migrations.CreateModel(
            name="DestinationSecretChallenge",
            fields=[
                ("id", models.UUIDField(
                    default=uuid.uuid4, editable=False, primary_key=True, serialize=False,
                )),
                ("account_id", models.UUIDField()),
                ("project_id", models.UUIDField()),
                ("membership_id", models.UUIDField()),
                ("membership_updated_at", models.DateTimeField()),
                ("endpoint_revision", models.DateTimeField()),
                ("operation", models.CharField(max_length=6)),
                ("method", models.CharField(max_length=5)),
                ("identity_digest", models.CharField(max_length=64)),
                ("mfa_confirmed_at", models.DateTimeField(null=True)),
                ("code_digest", models.CharField(blank=True, max_length=64)),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("expires_at", models.DateTimeField()),
                ("used_at", models.DateTimeField(null=True)),
                ("session", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to="controlplane.controltoken",
                )),
                ("endpoint", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to="webhooks.endpoint",
                )),
            ],
            options={
                "indexes": [models.Index(
                    fields=["session", "created_at"], name="dest_stepup_session_created",
                )],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(operation__in=["reveal", "rotate"]),
                        name="dest_stepup_operation",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(method__in=["totp", "email"], attempts__lte=5),
                        name="dest_stepup_method_attempts",
                    ),
                ],
            },
        ),
        migrations.RunPython(restrict_nonowner_access, restore_nonowner_access),
    ]
