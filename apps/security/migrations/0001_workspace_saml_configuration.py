import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0020_endpoint_transport_foundation")]

    operations = [
        migrations.CreateModel(
            name="WorkspaceSAMLConfiguration",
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
                ("contract_expires_at", models.DateTimeField(blank=True, null=True)),
                ("idp_entity_id", models.CharField(blank=True, max_length=1024)),
                ("idp_sso_url", models.URLField(blank=True, max_length=2048)),
                ("idp_signing_certificate", models.TextField(blank=True)),
                ("certificate_sha256", models.CharField(blank=True, max_length=64)),
                ("certificate_expires_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "account",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="saml_configuration",
                        to="webhooks.account",
                    ),
                ),
            ],
        ),
    ]
