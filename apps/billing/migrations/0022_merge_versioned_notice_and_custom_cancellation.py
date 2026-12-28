from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0021_custom_pending_cancellation"),
        ("billing", "0021_versioned_hold_expiry_notice"),
    ]

    operations = []
