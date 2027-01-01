"""Opt-in dispatch pacing. Existing receivers retain their current policy."""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0029_join_payload_and_main_histories")]
    operations = [
        migrations.AddField(
            model_name="endpoint",
            name="dispatch_rps",
            field=models.IntegerField(editable=False, null=True),
        ),
    ]
