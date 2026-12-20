"""Expand destination identity without enabling unsupported transports."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0019_api_key_scope_foundation")]

    operations = [
        migrations.AddField(
            model_name="endpoint",
            name="transport",
            field=models.CharField(
                max_length=7, choices=[("http", "HTTP"), ("polling", "Polling")],
                default="http", db_default="http", editable=False,
            ),
        ),
        migrations.AddConstraint(
            model_name="endpoint",
            constraint=models.CheckConstraint(
                condition=models.Q(transport="http"),
                name="wh_endpoint_http_transport_only",
            ),
        ),
    ]
