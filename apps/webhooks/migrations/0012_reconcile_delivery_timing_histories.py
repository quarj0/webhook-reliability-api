"""Converge existing production and development migration histories."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("webhooks", "0009_delivery_attempt_timing"),
        ("webhooks", "0011_usagemonthly_go_events_ingested"),
    ]
    operations = []
