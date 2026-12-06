import uuid

from django.db import migrations, models


def preserve_previous_configurations(apps, schema_editor):
    endpoints = apps.get_model("webhooks", "Endpoint").objects.using(
        schema_editor.connection.alias,
    )
    # Without a preference field, an untouched endpoint and an explicit Off
    # have the same NULL epoch. Preserve both as Off rather than opt users in.
    endpoints.filter(auto_replay_epoch__isnull=True).update(auto_replay_preference=False)
    endpoints.filter(auto_replay_epoch__isnull=False).update(auto_replay_preference=True)


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0014_endpoint_auto_replay_epoch")]

    operations = [
        migrations.AddField(
            model_name="endpoint",
            name="auto_replay_preference",
            field=models.BooleanField(default=None, editable=False, null=True),
        ),
        migrations.RunPython(preserve_previous_configurations, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="endpoint",
            name="auto_replay_epoch",
            field=models.UUIDField(default=uuid.uuid4, editable=False, null=True),
        ),
    ]
