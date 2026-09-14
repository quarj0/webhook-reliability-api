import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0002_saas_multitenancy")]

    operations = [
        migrations.AddField(
            model_name="project",
            name="monthly_event_quota",
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name="UsageMonthly",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("period_start", models.DateField()),
                ("events_ingested", models.PositiveBigIntegerField(default=0)),
                ("delivery_attempts", models.PositiveBigIntegerField(default=0)),
                ("events_delivered", models.PositiveBigIntegerField(default=0)),
                ("events_failed", models.PositiveBigIntegerField(default=0)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "project",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="usage_months",
                        to="webhooks.project",
                    ),
                ),
            ],
            options={
                "ordering": ["-period_start"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("project", "period_start"),
                        name="uniq_project_usage_month",
                    )
                ],
                "indexes": [
                    models.Index(fields=["period_start"], name="wh_usage_period_idx"),
                ],
            },
        ),
    ]
