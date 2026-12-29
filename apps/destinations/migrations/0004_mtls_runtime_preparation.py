from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("destinations", "0003_inbound_mtls_credential_preparation")]
    operations = [
        migrations.AddField(
            model_name="projectmtlsentitlement",
            name="runtime_inbound",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="projectmtlsentitlement",
            name="runtime_outbound",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="endpointmtlscredential",
            name="required_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
    ]
