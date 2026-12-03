import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def guard_reverse(apps, schema_editor):
    alias = schema_editor.connection.alias
    if apps.get_model("alerts", "ProjectNotificationChannel").objects.using(alias).exists():
        raise RuntimeError("Switch all notification channels to email before rollback.")
    for name in ("FailureAlertOutbox", "RecoveryAlertOutbox"):
        if apps.get_model("alerts", name).objects.using(alias).exclude(
            channel_kind="email", channel_revision__isnull=True,
        ).filter(status__in=("pending", "sending")).exists():
            raise RuntimeError("Drain or suppress external notification outboxes before rollback.")


class Migration(migrations.Migration):
    dependencies = [
        ("alerts", "0008_notification_activity_indexes"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="ProjectNotificationChannel",
            fields=[
                ("project", models.OneToOneField(primary_key=True, serialize=False,
                    on_delete=django.db.models.deletion.CASCADE, to="webhooks.project")),
                ("owner", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                    to=settings.AUTH_USER_MODEL)),
                ("kind", models.CharField(
                    max_length=16, choices=[("slack", "Slack"), ("webhook", "Custom webhook")],
                )),
                ("revision", models.UUIDField(default=uuid.uuid4, editable=False)),
                ("ciphertext", models.TextField()),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
        ),
        *[
            migrations.AddField(model_name=model, name=name, field=field)
            for model in ("failurealertoutbox", "recoveryalertoutbox")
            for name, field in (
                ("channel_kind", models.CharField(
                    max_length=16, default="email", db_default="email",
                )),
                ("channel_revision", models.UUIDField(null=True, blank=True)),
            )
        ],
        migrations.RunPython(migrations.RunPython.noop, guard_reverse),
    ]
