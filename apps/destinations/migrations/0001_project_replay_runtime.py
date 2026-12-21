from django.db import migrations, models
from django.db.models.deletion import CASCADE


class Migration(migrations.Migration):
    initial = True
    dependencies = [("webhooks", "0022_endpoint_auto_replay_policy_foundation")]
    operations = [
        migrations.CreateModel(
            name="ProjectReplayRuntime",
            fields=[
                ("project", models.OneToOneField(
                    on_delete=CASCADE, primary_key=True, serialize=False, to="webhooks.project",
                )),
                ("handoff_epoch", models.UUIDField()),
                ("plan", models.CharField(max_length=4)),
                ("verified_until", models.DateTimeField()),
                ("policies", models.JSONField(default=dict)),
            ],
        ),
    ]
