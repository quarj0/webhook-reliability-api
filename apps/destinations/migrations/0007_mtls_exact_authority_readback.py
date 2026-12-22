from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("destinations", "0006_mtls_self_service_fence")]
    operations = [
        migrations.AddField(
            model_name="projectmtlsentitlement", name="inbound_verified_until",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="projectmtlsentitlement", name="listener_verified_until",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="projectmtlsentitlement", name="listener_hostname",
            field=models.CharField(blank=True, default="", editable=False, max_length=253),
        ),
        migrations.AddField(
            model_name="projectmtlsentitlement", name="verified_contract_id",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="projectmtlsentitlement", name="verified_handoff_epoch",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="endpointmtlscredential", name="projection_verified_generation",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="endpointmtlscredential", name="projection_verified_until",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
    ]
