from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("alerts", "0002_alter_failurealertpreference_id_and_more")]

    operations = [
        migrations.AddField(
            model_name="failurealertratewindow",
            name="test_email_count",
            field=models.PositiveSmallIntegerField(default=0, db_default=0),
        ),
    ]
