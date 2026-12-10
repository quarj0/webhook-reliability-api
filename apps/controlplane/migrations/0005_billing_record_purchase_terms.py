from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("controlplane", "0004_billing_refunds")]
    operations = [
        migrations.AddField(
            model_name="billingrecord",
            name="purchase_terms",
            field=models.JSONField(blank=True, editable=False, null=True),
        ),
    ]
