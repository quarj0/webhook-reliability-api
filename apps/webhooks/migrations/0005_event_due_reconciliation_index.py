from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0004_event_delivery_lease")]

    operations = [
        migrations.AddIndex(
            model_name="event",
            index=models.Index(
                fields=["status", "next_attempt_at"],
                name="wh_event_status_next_idx",
            ),
        ),
    ]
