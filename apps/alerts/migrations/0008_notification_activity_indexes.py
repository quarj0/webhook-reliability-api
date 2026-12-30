from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("alerts", "0007_notification_credits")]
    operations = [
        migrations.AddIndex(model_name="failurealertoutbox",
            index=models.Index(fields=["project", "created_at"], name="alert_failure_proj_time")),
        migrations.AddIndex(model_name="recoveryalertoutbox",
            index=models.Index(fields=["project", "created_at"], name="alert_recovery_proj_time")),
    ]
