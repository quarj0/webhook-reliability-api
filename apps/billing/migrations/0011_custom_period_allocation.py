"""Separate Custom source escrow; no payment or runtime activation."""

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


def refuse_loss(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute("LOCK TABLE billing_customgoperiodallocation IN ACCESS EXCLUSIVE MODE")
    if apps.get_model("billing", "CustomGoPeriodAllocation").objects.exists():
        raise RuntimeError("Custom escrow history requires exact reconciliation and preservation.")


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0010_custom_checkout_authority"),
        ("webhooks", "0026_scoped_project_resource_keys"),
    ]
    operations = [
        migrations.CreateModel(
            name="CustomGoPeriodAllocation",
            fields=[
                ("period", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    primary_key=True, serialize=False, to="billing.customworkspaceperiod",
                )),
                ("workspace", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to="webhooks.account",
                )),
                ("target_id", models.UUIDField()),
                ("terms_digest", models.CharField(max_length=64)),
                ("runtime_manifest_digest", models.CharField(max_length=64)),
                ("project_ids", models.JSONField()),
                ("units", models.PositiveBigIntegerField()),
                ("reserved_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("prepared_at", models.DateTimeField(null=True)),
                ("preparation_expires_at", models.DateTimeField(null=True)),
                ("preparation_digest", models.CharField(max_length=64, blank=True)),
                ("activation_confirmed_at", models.DateTimeField(null=True)),
                ("activation_digest", models.CharField(max_length=64, blank=True)),
                ("seal_requested_at", models.DateTimeField(null=True)),
                ("sealed_at", models.DateTimeField(null=True)),
                ("consumed", models.PositiveBigIntegerField(null=True)),
                ("project_usage", models.JSONField(null=True)),
                ("reconciled_at", models.DateTimeField(null=True)),
            ],
            options={"constraints": [
                models.UniqueConstraint(
                    fields=["workspace"], condition=models.Q(reconciled_at__isnull=True),
                    name="one_unsettled_custom_escrow",
                ),
                models.CheckConstraint(
                    condition=models.Q(units__gte=1000000, units__lte=10000000),
                    name="custom_escrow_units_range",
                ),
                models.CheckConstraint(
                    condition=(
                        models.Q(prepared_at__isnull=True, preparation_expires_at__isnull=True,
                                 preparation_digest="", activation_confirmed_at__isnull=True,
                                 activation_digest="")
                        | models.Q(prepared_at__isnull=False, preparation_expires_at__isnull=False,
                                   preparation_expires_at__gt=models.F("prepared_at"),
                                   preparation_digest__regex=r"^[a-f0-9]{64}$",
                                   activation_confirmed_at__isnull=False,
                                   activation_digest__regex=r"^[a-f0-9]{64}$")
                    ),
                    name="custom_escrow_activation",
                ),
                models.CheckConstraint(
                    condition=(
                        models.Q(reconciled_at__isnull=True, sealed_at__isnull=True,
                                 consumed__isnull=True, project_usage__isnull=True)
                        | models.Q(reconciled_at__isnull=False, sealed_at__isnull=False,
                                   seal_requested_at__isnull=False, consumed__isnull=False,
                                   consumed__lte=models.F("units"), project_usage__isnull=False)
                    ),
                    name="custom_escrow_reconciliation",
                ),
            ]},
        ),
        migrations.RunPython(migrations.RunPython.noop, refuse_loss),
    ]
