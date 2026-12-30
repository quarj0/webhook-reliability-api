from django.db import migrations, models


def mark_unverified(apps, schema_editor):
    record = apps.get_model("controlplane", "BillingRecord")
    record.objects.using(schema_editor.connection.alias).filter(
        status="pending", provider_status="",
    ).update(status="unverified")


class Migration(migrations.Migration):
    dependencies = [("controlplane", "0008_billingrecord_team_allowance_window")]
    operations = [
        migrations.AddField(
            model_name="billingrecord",
            name="provider_status",
            field=models.CharField(blank=True, default="", max_length=20),
        ),
        migrations.AddField(
            model_name="billingrecord",
            name="next_verification_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name="billingrecord",
            name="unissued_checkout_identity",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="billingrecord",
            name="checkout_absent_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="billingrecord",
            name="status",
            field=models.CharField(
                choices=[
                    ("unverified", "Awaiting provider verification"),
                    ("pending", "Paystack pending"),
                    ("succeeded", "Succeeded"),
                    ("failed", "Failed"),
                    ("abandoned", "Abandoned"),
                    ("refunded", "Refunded"),
                ],
                max_length=20,
            ),
        ),
        migrations.RunPython(mark_unverified, migrations.RunPython.noop),
    ]
