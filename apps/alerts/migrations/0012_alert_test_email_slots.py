from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("alerts", "0011_alert_channel_fanout")]

    operations = [
        migrations.AddField(
            model_name="failurealertratewindow",
            name="test_email_count",
            field=models.PositiveSmallIntegerField(default=0, db_default=0),
        ),
    ]
