"""Add an explicit, opt-in signing protocol while retaining legacy HMAC defaults."""

from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


def require_no_standard_destinations(apps, schema_editor):
    endpoint = apps.get_model("webhooks", "Endpoint")
    if endpoint.objects.using(schema_editor.connection.alias).filter(
        signing_protocol="standard_webhooks",
    ).exists():
        raise IrreversibleError("Standard Webhooks signing keys would be lost by rollback.")



class Migration(migrations.Migration):
    dependencies = [("webhooks", "0022_endpoint_auto_replay_policy_foundation")]

    operations = [
        migrations.AddField(
            model_name="endpoint", name="standard_signing_secret_ciphertext",
            field=models.TextField(default="", db_default="", blank=True, editable=False),
        ),
        migrations.AddField(
            model_name="endpoint", name="signing_protocol",
            field=models.CharField(
                max_length=20,
                choices=[
                    ("hookstride_hmac", "Hookstride HMAC SHA-256"),
                    ("standard_webhooks", "Standard Webhooks"),
                ],
                default="hookstride_hmac", db_default="hookstride_hmac", editable=False,
            ),
        ),
        migrations.AddConstraint(
            model_name="endpoint",
            constraint=models.CheckConstraint(
                condition=models.Q(signing_protocol__in=["hookstride_hmac", "standard_webhooks"]),
                name="wh_endpoint_signing_protocol_valid",
            ),
        ),
        migrations.AddConstraint(
            model_name="endpoint",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(
                        signing_protocol="hookstride_hmac", standard_signing_secret_ciphertext="",
                    )
                    | (
                        models.Q(
                            signing_protocol="standard_webhooks", signing_secret_ciphertext="",
                            signing_secret_legacy="",
                        )
                        & ~models.Q(standard_signing_secret_ciphertext="")
                    )
                ),
                name="wh_endpoint_signing_key_protocol",
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, require_no_standard_destinations),
    ]
