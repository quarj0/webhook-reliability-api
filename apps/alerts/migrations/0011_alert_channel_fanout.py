import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def guard_reverse(apps, schema_editor):
    alias = schema_editor.connection.alias
    if apps.get_model("alerts", "ProjectAlertChannelMode").objects.using(alias).exists():
        raise RuntimeError("Cannot roll back while independent alert settings exist.")
    if apps.get_model("alerts", "AlertChannelDelivery").objects.using(alias).exists():
        raise RuntimeError("Alert delivery history cannot be dropped during rollback.")


class Migration(migrations.Migration):
    dependencies = [
        ("alerts", "0010_failure_issue_mutes"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ProjectAlertChannelMode",
            fields=[
                ("project", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    primary_key=True, serialize=False, to="webhooks.project",
                )),
            ],
        ),
        migrations.CreateModel(
            name="ProjectAlertChannel",
            fields=[
                ("id", models.BigAutoField(
                    auto_created=True, primary_key=True, serialize=False, verbose_name="ID",
                )),
                ("kind", models.CharField(max_length=16)),
                ("enabled", models.BooleanField(default=False)),
                ("revision", models.UUIDField(default=uuid.uuid4, editable=False)),
                ("ciphertext", models.TextField(blank=True, default="")),
                ("owner", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL,
                )),
                ("project", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to="webhooks.project",
                )),
            ],
            options={"constraints": [
                models.UniqueConstraint(
                    fields=("project", "owner", "kind"), name="alert_channel_owner_kind",
                ),
                models.CheckConstraint(
                    condition=models.Q(kind__in=[
                        "email", "webhook", "slack", "discord", "teams", "pagerduty",
                    ]),
                    name="alert_channel_kind_valid",
                ),
            ]},
        ),
        migrations.CreateModel(
            name="AlertChannelDelivery",
            fields=[
                ("id", models.UUIDField(
                    default=uuid.uuid4, editable=False, primary_key=True, serialize=False,
                )),
                ("channel_kind", models.CharField(max_length=16)),
                ("channel_revision", models.UUIDField()),
                ("status", models.CharField(
                    choices=[("pending", "Pending"), ("sending", "Sending"), ("sent", "Sent"),
                             ("suppressed", "Suppressed"), ("exhausted", "Exhausted")],
                    default="pending", max_length=16,
                )),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("next_attempt_at", models.DateTimeField(blank=True, null=True)),
                ("lease_id", models.UUIDField(blank=True, editable=False, null=True)),
                ("lease_until", models.DateTimeField(blank=True, null=True)),
                ("sent_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("failure", models.ForeignKey(
                    null=True, on_delete=django.db.models.deletion.CASCADE,
                    to="alerts.failurealertoutbox",
                )),
                ("recovery", models.ForeignKey(
                    null=True, on_delete=django.db.models.deletion.CASCADE,
                    to="alerts.recoveryalertoutbox",
                )),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=(
                            models.Q(failure__isnull=False, recovery__isnull=True)
                            | models.Q(failure__isnull=True, recovery__isnull=False)
                        ),
                        name="alert_channel_delivery_one_parent",
                    ),
                    models.UniqueConstraint(
                        fields=("failure", "channel_kind"),
                        name="alert_channel_delivery_once_failure",
                    ),
                    models.UniqueConstraint(
                        fields=("recovery", "channel_kind"),
                        name="alert_channel_delivery_once_recovery",
                    ),
                ],
                "indexes": [models.Index(
                    fields=["status", "next_attempt_at"], name="alert_channel_delivery_due",
                )],
            },
        ),
        migrations.RunPython(migrations.RunPython.noop, guard_reverse),
    ]
