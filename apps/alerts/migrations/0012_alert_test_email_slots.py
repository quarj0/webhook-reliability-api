from django.db import migrations, models

from ._shared_test_email_count import AddSharedTestEmailCount


class Migration(migrations.Migration):
    dependencies = [("alerts", "0011_alert_channel_fanout")]

    operations = [
        AddSharedTestEmailCount(
            model_name="failurealertratewindow",
            name="test_email_count",
            field=models.PositiveSmallIntegerField(default=0, db_default=0),
        ),
    ]
