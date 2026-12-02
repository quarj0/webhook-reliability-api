import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("alerts", "0005_project_alert_policy"),
        ("webhooks", "0010_outbound_acceptance_receipt"),
    ]
    operations = [
        migrations.CreateModel(
            name="WorkspaceAlertAdmissionLock",
            fields=[
                ("account", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE, primary_key=True,
                    serialize=False, to="webhooks.account",
                )),
            ],
        ),
    ]
