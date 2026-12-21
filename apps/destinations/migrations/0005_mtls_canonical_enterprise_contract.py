import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0006_workspaceenterprisecontract"),
        ("destinations", "0004_mtls_runtime_preparation"),
    ]

    operations = [
        migrations.AddField(
            model_name="endpointmtlscredential",
            name="enterprise_contract",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="billing.workspaceenterprisecontract",
            ),
        ),
        migrations.AddField(
            model_name="inboundmtlscredential",
            name="enterprise_contract",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="billing.workspaceenterprisecontract",
            ),
        ),
    ]
