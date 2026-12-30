from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("controlplane", "0011_restore_dev_marketplace_schema")]

    operations = [
        migrations.AddField(
            model_name="controltoken", name="login_ip",
            field=models.GenericIPAddressField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="controltoken", name="login_device",
            field=models.CharField(blank=True, editable=False, max_length=64, null=True),
        ),
        migrations.AddField(
            model_name="controltoken", name="login_metadata_source",
            field=models.CharField(blank=True, editable=False, max_length=20, null=True),
        ),
        migrations.AddIndex(
            model_name="controltoken",
            index=models.Index(
                fields=["expires_at"], name="ctl_session_metadata_exp_idx",
                condition=models.Q(login_metadata_source__isnull=False),
            ),
        ),
    ]
