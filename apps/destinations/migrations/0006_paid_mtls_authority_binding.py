"""Bind each prepared TLS credential to a single commercial authority."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("controlplane", "0017_projectsubscription_security_entitlement_epoch"),
        ("destinations", "0005_mtls_canonical_enterprise_contract"),
    ]

    operations = [
        operation
        for model, constraint in (
            ("endpointmtlscredential", "mtls_outbound_authority_binding"),
            ("inboundmtlscredential", "mtls_inbound_authority_binding"),
        )
        for operation in (
            migrations.AddField(
                model_name=model,
                name="paid_subscription",
                field=models.ForeignKey(
                    blank=True,
                    null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name="+",
                    to="controlplane.projectsubscription",
                ),
            ),
            migrations.AddField(
                model_name=model,
                name="paid_security_epoch",
                field=models.UUIDField(blank=True, editable=False, null=True),
            ),
            migrations.AddConstraint(
                model_name=model,
                constraint=models.CheckConstraint(
                    condition=(
                        models.Q(paid_subscription__isnull=True, paid_security_epoch__isnull=True)
                        | models.Q(
                            enterprise_contract__isnull=True, paid_security_epoch__isnull=False
                        )
                    ),
                    name=constraint,
                ),
            ),
        )
    ]
