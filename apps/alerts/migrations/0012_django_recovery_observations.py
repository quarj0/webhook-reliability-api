import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("alerts", "0011_alert_channel_fanout"),
        ("webhooks", "0014_endpoint_auto_replay_epoch"),
    ]

    operations = [
        migrations.CreateModel(
            name="DjangoDestinationRecoveryState",
            fields=[
                ("destination", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE, primary_key=True,
                    serialize=False, to="webhooks.endpoint",
                )),
                ("destination_version", models.DateTimeField()),
                ("latest_result_at", models.DateTimeField(blank=True, null=True)),
                ("recent_unavailable", models.PositiveSmallIntegerField(default=0)),
                ("outage_open", models.BooleanField(default=False)),
            ],
        ),
        migrations.CreateModel(
            name="DjangoDestinationRecoveryNotice",
            fields=[
                ("id", models.BigAutoField(
                    auto_created=True, primary_key=True, serialize=False, verbose_name="ID",
                )),
                ("destination_version", models.DateTimeField()),
                ("observed_at", models.DateTimeField()),
                ("kind", models.CharField(
                    choices=[
                        ("destination_unavailable", "Destination Unavailable"),
                        ("delivery_recovered", "Delivery Recovered"),
                    ],
                    max_length=24,
                )),
                ("attempt", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE, to="webhooks.deliveryattempt",
                )),
                ("destination", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to="webhooks.endpoint",
                )),
            ],
            options={
                "indexes": [models.Index(
                    fields=["destination", "observed_at"], name="alert_django_recovery_dest_at",
                )],
            },
        ),
    ]
