"""Staging bridge: preserve retired identities without re-enrolling them."""

import hashlib
import uuid

import django.db.models.deletion
from django.db import migrations, models
from django.utils import timezone


def preserve_retired_identity_table(apps, schema_editor):
    table = "controlplane_retired_consumer_identity"
    quote = schema_editor.quote_name
    with schema_editor.connection.cursor() as cursor:
        if schema_editor.connection.vendor == "postgresql":
            cursor.execute(f"LOCK TABLE {quote(table)} IN ACCESS EXCLUSIVE MODE")
            # Index names are schema-wide. Keep every archive row and constraint
            # but move the old index names out of the live model's namespace.
            cursor.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname=current_schema() "
                "AND tablename=%s ORDER BY indexname", [table],
            )
            for (name,) in cursor.fetchall():
                suffix = hashlib.sha256(name.encode()).hexdigest()[:20]
                cursor.execute(
                    f"ALTER INDEX {quote(name)} RENAME TO {quote('retired_identity_' + suffix)}"
                )
        else:
            # Fresh SQLite fixtures have no retired identities. Refuse to alter
            # a nonempty archive on an unsupported migration backend.
            cursor.execute(f"SELECT EXISTS(SELECT 1 FROM {quote(table)})")
            if cursor.fetchone()[0]:
                raise RuntimeError("Nonempty retired identity archive requires PostgreSQL.")
            cursor.execute(f"DROP TABLE {quote(table)}")


class Migration(migrations.Migration):
    dependencies = [
        ("controlplane", "0010_billingrecord_reserved_plan"),
        ("controlplane", "0005_billing_record_purchase_terms"),
    ]

    operations = [
        migrations.RunPython(preserve_retired_identity_table),
        migrations.CreateModel(
            name="ExternalConsumerIdentity",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                (
                    "provider",
                    models.CharField(
                        choices=[("rapidapi", "RapidAPI")],
                        max_length=20,
                    ),
                ),
                ("external_id", models.CharField(max_length=255)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("last_seen_at", models.DateTimeField(default=timezone.now)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "project",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="external_consumer_identities",
                        to="webhooks.project",
                    ),
                ),
            ],
            options={
                "ordering": ["provider", "external_id"],
                "indexes": [
                    models.Index(
                        fields=["provider", "last_seen_at"],
                        name="ctl_ext_provider_seen_idx",
                    )
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("provider", "external_id"),
                        name="uniq_ctl_ext_provider_id",
                    ),
                    models.UniqueConstraint(
                        fields=("provider", "project"),
                        name="uniq_ctl_ext_provider_proj",
                    ),
                ],
            },
        ),
        migrations.AlterField(
            model_name="billingrecord", name="provider",
            field=models.CharField(
                choices=[("direct", "Direct"), ("rapidapi", "RapidAPI"), ("jojapi", "JoJ API")],
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name="projectsubscription", name="provider",
            field=models.CharField(
                choices=[("direct", "Direct"), ("rapidapi", "RapidAPI"),
                         ("jojapi", "JoJ API"), ("manual", "Manual")],
                max_length=20,
            ),
        ),
    ]
