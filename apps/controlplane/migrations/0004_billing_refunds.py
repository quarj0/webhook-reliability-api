"""Store verified Paystack refunds and the entitlement reconciliation outcome."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("controlplane", "0003_billing_record_abandoned"),
    ]

    operations = [
        migrations.AddField(
            model_name="billingrecord",
            name="credits_granted",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name="BillingRefund",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        primary_key=True, default=uuid.uuid4,
                        editable=False, serialize=False,
                    ),
                ),
                ("provider_refund_id", models.CharField(max_length=64, unique=True)),
                ("refund_reference", models.CharField(max_length=100, blank=True)),
                ("amount_minor", models.PositiveBigIntegerField()),
                ("currency", models.CharField(max_length=3)),
                ("status", models.CharField(
                    max_length=20, choices=[
                        ("pending", "Pending"),
                        ("processing", "Processing"),
                        ("needs-attention", "Needs attention"),
                        ("failed", "Failed"),
                        ("processed", "Processed"),
                    ],
                )),
                ("entitlement_adjusted", models.BooleanField(default=False)),
                ("reconciled", models.BooleanField(default=False)),
                ("requires_review", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("billing_record", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="refunds", to="controlplane.billingrecord",
                )),
            ],
            options={"ordering": ["-updated_at"]},
        ),
        migrations.AddIndex(
            model_name="billingrefund",
            index=models.Index(
                fields=["billing_record", "-updated_at"], name="ctl_refund_charge_recent"
            ),
        ),
    ]
