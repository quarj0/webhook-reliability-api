from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("controlplane", "0009_billingrecord_verification_state")]

    operations = [
        migrations.AddField(
            model_name="billingrecord",
            name="reserved_plan",
            field=models.JSONField(blank=True, null=True),
        ),
    ]
