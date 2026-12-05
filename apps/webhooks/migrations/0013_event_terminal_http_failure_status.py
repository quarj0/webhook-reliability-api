from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0012_reconcile_delivery_timing_histories")]
    operations = [
        migrations.AddField(
            model_name="event",
            name="terminal_http_failure_status",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
    ]
