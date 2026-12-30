import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("alerts", "0002_alter_failurealertpreference_id_and_more"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="RecoveryAlertPreference",
            fields=[
                ("id", models.BigAutoField(
                    auto_created=True, primary_key=True, serialize=False, verbose_name="ID",
                )),
                ("enabled", models.BooleanField(default=False)),
                ("enabled_at", models.DateTimeField(blank=True, null=True)),
                ("last_sequence", models.PositiveBigIntegerField(default=0)),
                ("history_gap", models.BooleanField(default=False)),
                ("project", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE, to="webhooks.project",
                )),
                ("owner", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL,
                )),
            ],
        ),
        migrations.CreateModel(
            name="RecoveryAlertOutbox",
            fields=[
                ("id", models.UUIDField(
                    default=uuid.uuid4, editable=False, primary_key=True, serialize=False,
                )),
                ("recipient_email", models.EmailField(max_length=254)),
                ("sequence", models.PositiveBigIntegerField()),
                ("destination_id", models.UUIDField()),
                ("kind", models.CharField(max_length=24)),
                ("observed_at", models.DateTimeField()),
                ("status", models.CharField(choices=[
                    ("pending", "Pending"), ("sending", "Sending"), ("sent", "Sent"),
                    ("suppressed", "Suppressed"), ("exhausted", "Exhausted"),
                ], default="pending", max_length=16)),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("next_attempt_at", models.DateTimeField(blank=True, null=True)),
                ("lease_id", models.UUIDField(blank=True, editable=False, null=True)),
                ("lease_until", models.DateTimeField(blank=True, null=True)),
                ("sent_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("project", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to="webhooks.project",
                )),
                ("owner", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("project", "sequence"), name="alert_unique_recovery_sequence",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(kind__in=["circuit_opened", "delivery_recovered"]),
                        name="alert_recovery_kind_valid",
                    ),
                ],
                "indexes": [models.Index(
                    fields=["status", "next_attempt_at"], name="alert_recovery_due_idx",
                )],
            },
        ),
    ]
