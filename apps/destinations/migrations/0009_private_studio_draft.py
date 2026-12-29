"""Customer-private draft, not a delivery or a project credential."""

import uuid

from django.db import migrations, models
import django.db.models.deletion


def restrict_nonowner_access(apps, editor):
    # The Django-owned control plane is the only application reader/writer.
    # There is no RLS policy for Go or any other non-owner role, even if a
    # database administrator accidentally grants generic relation privileges.
    if editor.connection.vendor == "postgresql":
        editor.execute("ALTER TABLE destinations_studiodraft ENABLE ROW LEVEL SECURITY")


def restore_nonowner_access(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute("ALTER TABLE destinations_studiodraft DISABLE ROW LEVEL SECURITY")


class Migration(migrations.Migration):
    dependencies = [
        ("controlplane", "0019_cli_device_revocation_fence"),
        ("destinations", "0008_customer_portal"),
        ("webhooks", "0028_project_data_plane_synced_at"),
    ]
    operations = [
        migrations.CreateModel(
            name="StudioDraft",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "membership",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+", to="controlplane.accountmembership",
                    ),
                ),
                (
                    "project",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+", to="webhooks.project",
                    ),
                ),
                ("revision", models.UUIDField(default=uuid.uuid4, editable=False)),
                ("ciphertext", models.TextField(editable=False)),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("membership", "project"), name="uniq_studio_member_project",
                    ),
                ],
            },
        ),
        migrations.RunPython(restrict_nonowner_access, restore_nonowner_access),
    ]
