import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("ingress", "0003_registration_keys"),
    ]

    operations = [
        migrations.CreateModel(
            name="EndpointDeliveryContract",
            fields=[
                (
                    "endpoint",
                    models.OneToOneField(
                        to="webhooks.endpoint",
                        on_delete=django.db.models.deletion.CASCADE,
                        primary_key=True,
                        serialize=False,
                        related_name="delivery_contract",
                    ),
                ),
                (
                    "payload_format",
                    models.CharField(
                        max_length=16,
                        default="envelope",
                        choices=[
                            ("envelope", "Signed standard envelope"),
                            ("raw", "Original JSON payload"),
                            ("mapped", "Mapped JSON fields"),
                        ],
                    ),
                ),
                ("field_map", models.JSONField(default=dict, blank=True)),
                (
                    "auth_mode",
                    models.CharField(
                        max_length=16,
                        default="signed",
                        choices=[
                            ("signed", "Signed webhook"),
                            ("bearer", "Bearer token and signed webhook"),
                            ("api_key", "X-Api-Key and signed webhook"),
                        ],
                    ),
                ),
                (
                    "credential_ciphertext",
                    models.CharField(
                        max_length=2048,
                        default="",
                        blank=True,
                    ),
                ),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
        ),
        migrations.CreateModel(
            name="EventDeliverySnapshot",
            fields=[
                (
                    "event",
                    models.OneToOneField(
                        to="webhooks.event",
                        on_delete=django.db.models.deletion.CASCADE,
                        primary_key=True,
                        serialize=False,
                        related_name="delivery_snapshot",
                    ),
                ),
                ("payload_format", models.CharField(max_length=16)),
                ("field_map", models.JSONField(default=dict, blank=True)),
                ("auth_mode", models.CharField(max_length=16, default="signed")),
            ],
        ),
    ]
