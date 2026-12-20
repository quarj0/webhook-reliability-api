import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("ingress", "0013_testing_simulation_receipt")]

    operations = [
        migrations.CreateModel(
            name="TestingWorkspaceProject",
            fields=[
                ("id", models.UUIDField(
                    default=uuid.uuid4, editable=False, primary_key=True, serialize=False,
                )),
                ("name", models.CharField(max_length=100)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("account", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to="webhooks.account",
                )),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("account", "name"), name="testing_workspace_project_name_uniq",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="TestingWorkspaceSimulation",
            fields=[
                ("id", models.UUIDField(
                    default=uuid.uuid4, editable=False, primary_key=True, serialize=False,
                )),
                ("request_id", models.UUIDField()),
                ("submitted_at", models.DateTimeField()),
                ("expires_at", models.DateTimeField(db_index=True)),
                ("project", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    to="ingress.testingworkspaceproject",
                )),
            ],
            options={
                "indexes": [
                    models.Index(
                        fields=["project", "expires_at", "id"], name="testing_ws_sim_visible_idx",
                    ),
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("project", "request_id"), name="testing_workspace_sim_request_uniq",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(expires_at__gt=models.F("submitted_at")),
                        name="testing_workspace_sim_valid_expiry",
                    ),
                ],
            },
        ),
    ]
