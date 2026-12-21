"""Widen the validated scoped key constraint without touching existing grant identity."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0021_scoped_event_key_issuance")]
    operations = [
        migrations.RemoveConstraint(
            model_name="apikey", name="wh_api_key_event_scopes_only",
        ),
        migrations.AddConstraint(
            model_name="apikey",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(scopes__isnull=True)
                    | models.Q(scopes=["events:read"])
                    | models.Q(scopes=["events:replay"])
                    | models.Q(scopes=["events:write"])
                    | models.Q(scopes=["metrics:read"])
                    | models.Q(scopes=["events:read", "events:replay"])
                    | models.Q(scopes=["events:read", "events:write"])
                    | models.Q(scopes=["events:read", "metrics:read"])
                    | models.Q(scopes=["events:replay", "events:write"])
                    | models.Q(scopes=["events:replay", "metrics:read"])
                    | models.Q(scopes=["events:write", "metrics:read"])
                    | models.Q(scopes=["events:read", "events:replay", "events:write"])
                    | models.Q(scopes=["events:read", "events:replay", "metrics:read"])
                    | models.Q(scopes=["events:read", "events:write", "metrics:read"])
                    | models.Q(scopes=["events:replay", "events:write", "metrics:read"])
                    | models.Q(scopes=[
                        "events:read", "events:replay", "events:write", "metrics:read",
                    ])
                ),
                name="wh_api_key_event_scopes_only",
            ),
        ),
    ]
