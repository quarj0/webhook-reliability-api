from django.db import migrations, models

from ._shared_timing import AddSharedTimingField


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0008_event_delivery_publish_after")]
    operations = [
        AddSharedTimingField(
            "deliveryattempt",
            "internal_pre_dispatch_ms",
            models.PositiveIntegerField(blank=True, null=True),
        ),
        AddSharedTimingField(
            "deliveryattempt",
            "receiver_response_ms",
            models.PositiveIntegerField(blank=True, null=True),
        ),
    ]
