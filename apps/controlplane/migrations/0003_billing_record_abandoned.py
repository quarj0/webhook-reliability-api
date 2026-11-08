"""Track provider-confirmed abandoned Paystack checkouts separately from failures."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("controlplane", "0002_passwordless_workspaces"),
    ]

    operations = [
        migrations.AlterField(
            model_name="billingrecord",
            name="status",
            field=models.CharField(
                max_length=20,
                choices=[
                    ("pending", "Pending"),
                    ("succeeded", "Succeeded"),
                    ("failed", "Failed"),
                    ("abandoned", "Abandoned"),
                    ("refunded", "Refunded"),
                ],
            ),
        ),
    ]
