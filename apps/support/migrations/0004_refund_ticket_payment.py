import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("support", "0003_supportemailoutbox_retry"),
        ("controlplane", "0004_billing_refunds"),
    ]

    operations = [
        migrations.AddField(
            model_name="supportticket",
            name="payment_record",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="support_refund_tickets",
                to="controlplane.billingrecord",
            ),
        ),
        migrations.AddField(
            model_name="supportticket",
            name="refund_reason",
            field=models.CharField(blank=True, max_length=32),
        ),
        migrations.AddField(
            model_name="supportticket",
            name="refund_requires_review",
            field=models.BooleanField(default=False),
        ),
    ]
