"""Add expiring, owner-scoped USD quotes without changing existing purchases."""

import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("controlplane", "0005_billing_record_purchase_terms"),
    ]
    operations = [
        migrations.CreateModel(
            name="UsdCheckoutQuote",
            fields=[
                ("id", models.UUIDField(
                    default=uuid.uuid4, editable=False, primary_key=True, serialize=False,
                )),
                ("plan_code", models.CharField(max_length=8)),
                ("bundles", models.PositiveSmallIntegerField()),
                ("list_amount_minor", models.PositiveIntegerField()),
                ("fx_source", models.CharField(max_length=64)),
                ("fx_observed_at", models.DateTimeField()),
                ("fx_ghs_per_usd", models.DecimalField(decimal_places=12, max_digits=16)),
                ("plan", models.JSONField()),
                ("expires_at", models.DateTimeField(db_index=True)),
                ("integration_identity", models.CharField(blank=True, max_length=64)),
                ("authorization_url", models.URLField(blank=True, max_length=2048)),
                ("owner", models.ForeignKey(
                    null=True, on_delete=django.db.models.deletion.SET_NULL,
                    to=settings.AUTH_USER_MODEL,
                )),
                ("project", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to="webhooks.project",
                )),
                ("record", models.OneToOneField(
                    null=True, on_delete=django.db.models.deletion.CASCADE,
                    to="controlplane.billingrecord",
                )),
            ],
        ),
    ]
