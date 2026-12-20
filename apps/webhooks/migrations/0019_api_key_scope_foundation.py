"""Persist the distinction between legacy and future restricted credentials."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0018_project_execution_environment")]

    operations = [
        migrations.AddField(
            model_name="apikey",
            name="scopes",
            field=models.JSONField(null=True, editable=False),
        ),
        migrations.AddConstraint(
            model_name="apikey",
            constraint=models.CheckConstraint(
                condition=models.Q(scopes__isnull=True),
                name="wh_api_key_legacy_scope_only",
            ),
        ),
    ]
