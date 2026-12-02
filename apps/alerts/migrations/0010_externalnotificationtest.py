import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("alerts", "0009_notification_channels"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="ExternalNotificationTest",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False,
                    primary_key=True, serialize=False)),
                ("channel_kind", models.CharField(max_length=16)),
                ("channel_revision", models.UUIDField()),
                ("status", models.CharField(default="pending", max_length=16, choices=[
                    ("pending", "Pending"), ("sending", "Sending"), ("sent", "Sent"),
                    ("suppressed", "Suppressed"), ("exhausted", "Exhausted"),
                ])),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("claimed_at", models.DateTimeField(blank=True, null=True)),
                ("sent_at", models.DateTimeField(blank=True, null=True)),
                ("window", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    to="alerts.failurealertratewindow",
                )),
                ("project", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to="webhooks.project",
                )),
                ("owner", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={"indexes": [
                models.Index(fields=["status", "created_at"], name="alert_test_due_idx"),
            ]},
        ),
    ]
