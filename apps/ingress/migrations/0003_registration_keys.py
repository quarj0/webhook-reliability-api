import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("ingress", "0002_source_secret_ciphertext_and_receipts")]

    operations = [
        migrations.CreateModel(
            name="ReferenceRegistrationKey",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        primary_key=True,
                        default=uuid.uuid4,
                        editable=False,
                        serialize=False,
                    ),
                ),
                ("name", models.CharField(max_length=120)),
                (
                    "prefix",
                    models.CharField(max_length=16, unique=True, editable=False),
                ),
                (
                    "key_hash",
                    models.CharField(max_length=64, unique=True, editable=False),
                ),
                ("last_four", models.CharField(max_length=4, editable=False)),
                ("expires_at", models.DateTimeField()),
                ("is_active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "source",
                    models.ForeignKey(
                        to="ingress.incomingsource",
                        related_name="registration_keys",
                        on_delete=django.db.models.deletion.PROTECT,
                    ),
                ),
                (
                    "endpoint",
                    models.ForeignKey(
                        to="webhooks.endpoint",
                        related_name="reference_registration_keys",
                        on_delete=django.db.models.deletion.PROTECT,
                    ),
                ),
            ],
        ),
        migrations.AddIndex(
            model_name="referenceregistrationkey",
            index=models.Index(
                fields=["source", "endpoint"], name="ing_reg_src_endpoint"
            ),
        ),
    ]
