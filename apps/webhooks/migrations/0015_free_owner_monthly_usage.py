from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("webhooks", "0014_endpoint_auto_replay_epoch"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="FreeOwnerMonthlyUsage",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name="ID")),
                ("period_start", models.DateField()),
                ("used", models.PositiveBigIntegerField(default=0)),
                ("owner", models.ForeignKey(
                    db_constraint=False, on_delete=models.CASCADE, related_name="+",
                    to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={
                "constraints": [models.UniqueConstraint(
                    fields=("owner", "period_start"), name="uniq_free_owner_usage_month",
                )],
            },
        ),
    ]
