from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("ingress", "0009_dev_typed_route_legacy_fence")]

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
                ],
                max_length=20,
            ),
        ),
    ]
