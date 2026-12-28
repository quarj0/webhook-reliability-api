"""Join both independently retained review-only billing migration histories."""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0012_event_plan_legacy_reservation"),
        ("billing", "0013_custom_activation_witness"),
    ]
    operations = []
