# Standard Webhooks managed source choice.

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("ingress", "0012_dev_native_source_preview_choices"),
    ]

    operations = [
        migrations.AlterField(
            model_name="incomingsource",
            name="provider",
            field=models.CharField(
                choices=[
                    ("custom", "Custom HMAC SHA-256"),
                    ("paystack", "Paystack HMAC SHA-512"),
                    ("github", "GitHub HMAC SHA-256"),
                    ("stripe", "Stripe signed timestamp"),
                    ("shopify", "Shopify HMAC SHA-256"),
                    ("checkout", "Checkout.com"),
                    ("sumsub", "Sumsub"),
                    ("standard_webhooks", "Standard Webhooks"),
                    ("gitbucket", "GitBucket"),
                    ("medusa_cloud", "Medusa Cloud"),
                ],
                max_length=20,
            ),
        ),
    ]
