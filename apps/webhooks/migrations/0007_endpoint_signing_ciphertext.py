from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


def require_safe_reverse(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            "SELECT 1 FROM webhooks_endpoint WHERE signing_secret_ciphertext <> '' LIMIT 1"
        )
        if cursor.fetchone():
            raise IrreversibleError(
                "Encrypted destination keys exist. Retain the compatible reader and keyring; "
                "do not drop ciphertext or deploy an old plaintext-only worker."
            )


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0006_secure_delivery_diagnostics")]
    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.RenameField("endpoint", "signing_secret", "signing_secret_legacy"),
                migrations.AlterField(
                    "endpoint",
                    "signing_secret_legacy",
                    models.CharField(
                        db_column="signing_secret",
                        max_length=128,
                        default="",
                        blank=True,
                        editable=False,
                    ),
                ),
            ],
            database_operations=[],
        ),
        migrations.AddField(
            "endpoint",
            "signing_secret_ciphertext",
            models.TextField(default="", blank=True, editable=False),
        ),
        migrations.RunPython(migrations.RunPython.noop, require_safe_reverse),
    ]
