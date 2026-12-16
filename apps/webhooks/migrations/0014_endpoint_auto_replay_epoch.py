from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0013_event_terminal_http_failure_status")]

    operations = [
        migrations.AddField(
            model_name="endpoint",
            name="auto_replay_epoch",
            field=models.UUIDField(default=None, editable=False, null=True),
        ),
    ]
