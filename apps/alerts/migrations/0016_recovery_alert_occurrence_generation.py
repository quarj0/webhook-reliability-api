from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("alerts", "0015_merge_recovery_and_email_test_slots")]

    operations = [
        migrations.AddField(
            model_name="failurealertoutbox", name="go_destination_id",
            field=models.UUIDField(null=True, editable=False),
        ),
        migrations.AddField(
            model_name="failurealertoutbox", name="go_issue_http_status",
            field=models.PositiveSmallIntegerField(null=True, editable=False),
        ),
        migrations.AddConstraint(
            model_name="failurealertoutbox",
            constraint=models.CheckConstraint(
                condition=(models.Q(go_issue_http_status__isnull=True) | models.Q(
                    go_issue_http_status__gte=300, go_issue_http_status__lte=599,
                    go_event_id__isnull=False, go_destination_id__isnull=False,
                )), name="alert_go_issue_status_scope",
            ),
        ),
        migrations.AddConstraint(
            model_name="failurealertoutbox",
            constraint=models.CheckConstraint(
                condition=(models.Q(go_destination_id__isnull=True) | models.Q(
                    go_event_id__isnull=False,
                )), name="alert_go_destination_scope",
            ),
        ),        migrations.AddField(
            model_name="recoveryalertoutbox", name="go_generation",
            field=models.PositiveBigIntegerField(null=True, editable=False),
        ),
        migrations.AddConstraint(
            model_name="recoveryalertoutbox",
            constraint=models.UniqueConstraint(
                fields=("project", "destination_id", "go_generation"),
                condition=models.Q(go_generation__isnull=False),
                name="alert_unique_recovery_generation",
            ),
        ),
        migrations.AddConstraint(
            model_name="recoveryalertoutbox",
            constraint=models.CheckConstraint(
                condition=(models.Q(go_generation__isnull=True) | models.Q(
                    go_generation__gt=0, sequence__isnull=False,
                )),
                name="alert_recovery_generation_scope",
            ),
        ),
    ]
