"""Join the immutable versioned billing and separately invoiced portal term histories."""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0008_portaldomainterm"),
        ("billing", "0023_event_plan_free_after_custom"),
    ]
    operations = []
