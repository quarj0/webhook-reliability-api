import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("support", "0002_supportactionapproval"),
        ("controlplane", "0004_billing_refunds"),
    ]

    operations = [
        migrations.AddField(
            model_name="supportticket",
            name="refund_billing_record",
            field=models.ForeignKey(
                to="controlplane.billingrecord",
                null=True,
                blank=True,
                related_name="support_refund_tickets",
                on_delete=django.db.models.deletion.PROTECT,
            ),
        ),
    ]
