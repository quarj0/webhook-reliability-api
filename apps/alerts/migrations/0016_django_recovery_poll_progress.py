from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("alerts", "0015_merge_recovery_and_email_test_slots")]

    operations = [
        migrations.AddField(
            model_name="djangorecoveryauthority",
            name="reservation_generation",
            field=models.UUIDField(null=True, editable=False),
        ),
        migrations.AddField(
            model_name="djangorecoveryauthority",
            name="reservation_cursor",
            field=models.PositiveBigIntegerField(default=0),
        ),
    ]
