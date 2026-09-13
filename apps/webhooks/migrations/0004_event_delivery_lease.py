from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0003_usage_and_quota")]

    operations = [
        migrations.AddField(
            model_name="event",
            name="delivery_lease_id",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="event",
            name="delivery_lease_until",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddIndex(
            model_name="event",
            index=models.Index(
                fields=["status", "delivery_lease_until"],
                name="wh_event_delivery_lease_idx",
            ),
        ),
    ]
