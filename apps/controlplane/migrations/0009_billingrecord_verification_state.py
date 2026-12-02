from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("controlplane", "0008_billingrecord_team_allowance_window")]
    operations = [
        migrations.AddField(
            model_name="billingrecord",
            name="provider_status",
            field=models.CharField(blank=True, default="", max_length=20),
        ),
        migrations.AddField(
            model_name="billingrecord",
            name="next_verification_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name="billingrecord",
            name="unissued_checkout_identity",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="billingrecord",
            name="checkout_absent_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
