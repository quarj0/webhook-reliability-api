from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("controlplane", "0007_optional_dashboard_authenticator")]
    operations = [
        migrations.AddField(
            model_name="billingrecord",
            name="team_allowance_window",
            field=models.CharField(default="calendar_month", max_length=20),
        ),
    ]
