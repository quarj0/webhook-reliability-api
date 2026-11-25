from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0007_endpoint_signing_ciphertext")]
    operations = [
        migrations.AddField(
            "deliveryattempt",
            "internal_pre_dispatch_ms",
            models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            "deliveryattempt",
            "receiver_response_ms",
            models.PositiveIntegerField(blank=True, null=True),
        ),
    ]
