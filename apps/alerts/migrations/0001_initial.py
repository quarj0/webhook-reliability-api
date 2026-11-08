import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("webhooks", "0006_secure_delivery_diagnostics"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="FailureAlertPreference",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("enabled", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("owner", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    to=settings.AUTH_USER_MODEL,
                )),
                ("project", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="failure_alert_preference", to="webhooks.project",
                )),
            ],
        ),
        migrations.CreateModel(
            name="FailureAlertRateWindow",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("window_start", models.DateTimeField()),
                ("reserved_count", models.PositiveSmallIntegerField(default=0)),
                ("project", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    to="webhooks.project",
                )),
            ],
        ),
        migrations.CreateModel(
            name="FailureAlertOutbox",
            fields=[
                ("id", models.UUIDField(
                    default=uuid.uuid4, editable=False, primary_key=True,
                    serialize=False,
                )),
                ("recipient_email", models.EmailField(max_length=254)),
                ("status", models.CharField(
                    choices=[
                        ("pending", "Pending"),
                        ("sending", "Sending"),
                        ("sent", "Sent"),
                        ("suppressed", "Suppressed"),
                        ("exhausted", "Exhausted"),
                    ],
                    default="pending", max_length=16,
                )),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("next_attempt_at", models.DateTimeField(blank=True, null=True)),
                ("lease_id", models.UUIDField(blank=True, editable=False, null=True)),
                ("lease_until", models.DateTimeField(blank=True, null=True)),
                ("sent_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("event", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="failure_alert", to="webhooks.event",
                )),
                ("owner", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    to=settings.AUTH_USER_MODEL,
                )),
                ("project", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    to="webhooks.project",
                )),
            ],
        ),
        migrations.AddConstraint(
            model_name="failurealertratewindow",
            constraint=models.UniqueConstraint(
                fields=("project", "window_start"), name="alert_unique_project_hour",
            ),
        ),
        migrations.AddIndex(
            model_name="failurealertoutbox",
            index=models.Index(
                fields=["status", "next_attempt_at"], name="alert_outbox_due_idx",
            ),
        ),
    ]
