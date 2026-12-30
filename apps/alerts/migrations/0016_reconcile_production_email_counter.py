"""Join the original production email-counter history to the Release 2 graph."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("alerts", "0003_alert_test_email_slots"),
        ("alerts", "0015_merge_recovery_and_email_test_slots"),
    ]

    operations = []
