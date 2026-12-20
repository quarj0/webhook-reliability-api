import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("ingress", "0012_dev_native_source_preview_choices")]

    operations = [
        migrations.CreateModel(
            name="TestingSimulationReceipt",
            fields=[
                ("id", models.UUIDField(
                    default=uuid.uuid4, editable=False, primary_key=True, serialize=False,
                )),
                ("request_id", models.UUIDField()),
                ("submitted_at", models.DateTimeField()),
                ("expires_at", models.DateTimeField(db_index=True)),
                ("binding", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    to="ingress.testingcommissioningbinding",
                )),
            ],
            options={
                "indexes": [
                    models.Index(
                        fields=["binding", "expires_at", "id"], name="testing_sim_visible_idx",
                    ),
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("binding", "request_id"), name="testing_sim_binding_request_uniq",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(expires_at__gt=models.F("submitted_at")),
                        name="testing_sim_expiry_after_submit",
                    ),
                ],
            },
        ),
    ]
