import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("alerts", "0006_workspace_alert_admission_lock"),
        ("controlplane", "0004_billing_refunds"),
    ]
    operations = [
        migrations.AddField(
            model_name="failurealertratewindow", name="paid_reserved_count",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="projectalertpolicy", name="paid_alerts_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.CreateModel(
            name="NotificationCreditPack",
            fields=[
                ("record", models.OneToOneField(primary_key=True, serialize=False,
                    on_delete=django.db.models.deletion.PROTECT, to="controlplane.billingrecord")),
                ("quantity", models.PositiveIntegerField()),
                ("remaining", models.PositiveIntegerField(default=0)),
                ("frozen", models.BooleanField(default=False)),
                ("checkout_issued", models.BooleanField(default=False)),
                ("provider_key_fingerprint", models.CharField(
                    max_length=64, blank=True, default="",
                )),
            ],
            options={"constraints": [
                models.CheckConstraint(
                    condition=models.Q(quantity__gt=0), name="alert_pack_positive",
                ),
                models.CheckConstraint(
                    condition=models.Q(remaining__lte=models.F("quantity")),
                    name="alert_pack_remaining_bound",
                ),
            ]},
        ),
        migrations.CreateModel(
            name="NotificationCreditReservation",
            fields=[
                ("outbox_id", models.UUIDField(primary_key=True, serialize=False)),
                ("pack", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                    to="alerts.notificationcreditpack")),
                ("project_id", models.UUIDField()),
                ("reserved_at", models.DateTimeField(auto_now_add=True)),
            ],
        ),
    ]
