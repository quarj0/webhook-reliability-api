"""Persist approved auto-replay policy shape without widening active runtime policy."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0020_endpoint_transport_foundation")]

    operations = [
        migrations.AddField(
            model_name="endpoint",
            name="auto_replay_trigger",
            field=models.CharField(
                max_length=24,
                choices=[
                    ("successful_delivery", "Successful delivery"),
                    ("scheduled_sweeps", "Scheduled sweeps"),
                ],
                default="successful_delivery", db_default="successful_delivery", editable=False,
            ),
        ),
        migrations.AddField(
            model_name="endpoint",
            name="auto_replay_max_replays",
            field=models.PositiveSmallIntegerField(default=1, db_default=1, editable=False),
        ),
        migrations.AddConstraint(
            model_name="endpoint",
            constraint=models.CheckConstraint(
                condition=models.Q(auto_replay_trigger__in=[
                    "successful_delivery", "scheduled_sweeps",
                ]),
                name="wh_endpoint_auto_replay_trigger_valid",
            ),
        ),
        migrations.AddConstraint(
            model_name="endpoint",
            constraint=models.CheckConstraint(
                condition=models.Q(auto_replay_max_replays__gte=1, auto_replay_max_replays__lte=10),
                name="wh_endpoint_auto_replay_cap_valid",
            ),
        ),
    ]
