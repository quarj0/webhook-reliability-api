import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("alerts", "0009_notification_channels")]
    operations = [
        migrations.AddField(
            model_name="failurealertoutbox",
            name="issue_http_status",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="failurealertoutbox",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(issue_http_status__isnull=True)
                    | models.Q(
                        event__isnull=False, issue_http_status__gte=300, issue_http_status__lte=599
                    )
                ),
                name="alert_failure_issue_valid_status",
            ),
        ),
        migrations.CreateModel(
            name="FailureAlertIssueMute",
            fields=[
                ("id", models.BigAutoField(
                    auto_created=True, primary_key=True, serialize=False, verbose_name="ID",
                )),
                ("http_status", models.PositiveSmallIntegerField()),
                ("ignored", models.BooleanField(default=False)),
                ("snoozed_until", models.DateTimeField(blank=True, null=True)),
                ("destination", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to="webhooks.endpoint"
                )),
                ("project", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to="webhooks.project"
                )),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("project", "destination", "http_status"),
                        name="one_failure_mute_per_issue",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(http_status__gte=300, http_status__lte=599),
                        name="failure_mute_valid_http_status",
                    ),
                    models.CheckConstraint(
                        condition=(
                            models.Q(ignored=True, snoozed_until__isnull=True)
                            | models.Q(ignored=False, snoozed_until__isnull=False)
                        ),
                        name="failure_mute_one_mode",
                    ),
                ],
            },
        ),
    ]
