import uuid

import django.db.models.deletion
from django.db import migrations, models


def attach_existing_endpoints(apps, schema_editor):
    Endpoint = apps.get_model("webhooks", "Endpoint")
    if not Endpoint.objects.filter(project__isnull=True).exists():
        return

    Account = apps.get_model("webhooks", "Account")
    Project = apps.get_model("webhooks", "Project")

    account, _ = Account.objects.get_or_create(
        slug="legacy",
        defaults={"name": "Legacy Account"},
    )
    project, _ = Project.objects.get_or_create(
        account=account,
        slug="default",
        defaults={"name": "Default"},
    )
    Endpoint.objects.filter(project__isnull=True).update(project=project)


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0001_initial")]

    operations = [
        migrations.CreateModel(
            name="Account",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("name", models.CharField(max_length=120)),
                ("slug", models.SlugField(max_length=80, unique=True)),
                ("is_active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["name"]},
        ),
        migrations.CreateModel(
            name="Project",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("name", models.CharField(max_length=120)),
                ("slug", models.SlugField(max_length=80)),
                ("is_active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "account",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="projects",
                        to="webhooks.account",
                    ),
                ),
            ],
            options={
                "ordering": ["account__name", "name"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("account", "slug"),
                        name="uniq_project_account_slug",
                    )
                ],
            },
        ),
        migrations.CreateModel(
            name="APIKey",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("name", models.CharField(max_length=120)),
                (
                    "prefix",
                    models.CharField(editable=False, max_length=16, unique=True),
                ),
                (
                    "key_hash",
                    models.CharField(editable=False, max_length=64, unique=True),
                ),
                ("last_four", models.CharField(editable=False, max_length=4)),
                ("is_active", models.BooleanField(default=True)),
                ("expires_at", models.DateTimeField(blank=True, null=True)),
                ("last_used_at", models.DateTimeField(blank=True, null=True)),
                ("revoked_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "project",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="api_keys",
                        to="webhooks.project",
                    ),
                ),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.AddField(
            model_name="endpoint",
            name="project",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="endpoints",
                to="webhooks.project",
            ),
        ),
        migrations.AddField(
            model_name="event",
            name="replayed_from",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="replays",
                to="webhooks.event",
            ),
        ),
        migrations.RunPython(attach_existing_endpoints, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="endpoint",
            name="project",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="endpoints",
                to="webhooks.project",
            ),
        ),
        migrations.AddIndex(
            model_name="endpoint",
            index=models.Index(
                fields=["project", "created_at"],
                name="wh_ep_proj_created_idx",
            ),
        ),
    ]
