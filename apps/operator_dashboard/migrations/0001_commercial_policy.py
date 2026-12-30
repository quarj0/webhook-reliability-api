from django.db import migrations, models


def seed_policy(apps, schema_editor):
    Policy = apps.get_model("operator_dashboard", "CommercialPolicy")
    Policy.objects.using(schema_editor.connection.alias).create(
        id=1, revision=1, configuration={
            "plans": {
                "free": {
                    "event_units": 50000,
                    "price_minor": 0,
                    "active_projects": 1,
                    "active_api_keys": 3,
                    "active_destinations": 3,
                    "active_sources": 2,
                    "active_routes": 5,
                    "reference_bindings": 100,
                    "registration_keys": 1,
                    "retention_days": 7,
                    "advanced_routing": False,
                    "payload_transformations": False,
                    "slack_alerts": False,
                    "paid_notification_credits": False,
                    "custom_webhook_alerts": False,
                    "advanced_recovery": False,
                    "advanced_analytics": False
                },
                "flex": {
                    "event_units": 25000,
                    "price_minor": 3000,
                    "active_projects": 3,
                    "active_api_keys": 10,
                    "active_destinations": 10,
                    "active_sources": 5,
                    "active_routes": 25,
                    "reference_bindings": 1000,
                    "registration_keys": 3,
                    "retention_days": 30,
                    "advanced_routing": True,
                    "payload_transformations": True,
                    "slack_alerts": True,
                    "paid_notification_credits": True,
                    "custom_webhook_alerts": False,
                    "advanced_recovery": False,
                    "advanced_analytics": False
                },
                "team": {
                    "event_units": 250000,
                    "price_minor": 19900,
                    "active_projects": 10,
                    "active_api_keys": 25,
                    "active_destinations": 25,
                    "active_sources": 15,
                    "active_routes": 100,
                    "reference_bindings": 10000,
                    "registration_keys": 10,
                    "retention_days": 90,
                    "advanced_routing": True,
                    "payload_transformations": True,
                    "slack_alerts": True,
                    "paid_notification_credits": True,
                    "custom_webhook_alerts": True,
                    "advanced_recovery": True,
                    "advanced_analytics": True
                }
            },
            "notification_pack": {
                "quantity": None,
                "amount_minor": None,
                "project_hour_limit": None,
                "workspace_hour_limit": None
            }
        },
    )


class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [
        migrations.CreateModel(
            name="CommercialPolicy",
            fields=[
                ("id", models.PositiveSmallIntegerField(
                    default=1, editable=False, primary_key=True, serialize=False,
                )),
                ("revision", models.PositiveBigIntegerField(default=1)),
                ("configuration", models.JSONField()),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
        ),
        migrations.RunPython(seed_policy, migrations.RunPython.noop),
    ]
