from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0007_endpoint_signing_ciphertext")]

    operations = [
        migrations.AddField(
            model_name="event",
            name="delivery_publish_after",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
    ]
