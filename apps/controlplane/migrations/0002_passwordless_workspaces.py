"""Passwordless identities, secure invitations, MFA and internal billing records."""

import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("controlplane", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="controltoken",
            name="mfa_verified_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="projectsubscription",
            name="provider",
            field=models.CharField(
                max_length=20,
                choices=[
                    ("direct", "Direct"),
                    ("rapidapi", "RapidAPI"),
                    ("jojapi", "JoJ API"),
                    ("manual", "Manual"),
                ],
            ),
        ),
        migrations.AlterField(
            model_name="accountmembership",
            name="role",
            field=models.CharField(
                choices=[
                    ("owner", "Owner"),
                    ("admin", "Admin"),
                    ("developer", "Developer"),
                    ("contributor", "Contributor"),
                    ("viewer", "Viewer"),
                ],
                default="viewer",
                max_length=20,
            ),
        ),
        migrations.CreateModel(
            name="EmailChallenge",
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
                ("email", models.EmailField(max_length=150, db_index=True)),
                ("workspace_name", models.CharField(max_length=120, blank=True)),
                ("code_digest", models.CharField(max_length=64)),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("expires_at", models.DateTimeField()),
                ("used_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "indexes": [
                    models.Index(
                        fields=["email", "-created_at"],
                        name="ctl_email_chal_recent_idx",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="OAuthIdentity",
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
                ("provider", models.CharField(max_length=32, default="google")),
                ("subject", models.CharField(max_length=255)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "user",
                    models.ForeignKey(
                        to=settings.AUTH_USER_MODEL,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="webhook_oauth_identities",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("provider", "subject"),
                        name="uniq_ctl_oauth_provider_subject",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="WorkspaceInvitation",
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
                ("email", models.EmailField(max_length=150)),
                (
                    "role",
                    models.CharField(
                        max_length=20,
                        choices=[
                            ("owner", "Owner"),
                            ("admin", "Admin"),
                            ("developer", "Developer"),
                            ("contributor", "Contributor"),
                            ("viewer", "Viewer"),
                        ],
                    ),
                ),
                ("token_digest", models.CharField(max_length=64, unique=True)),
                ("expires_at", models.DateTimeField()),
                ("accepted_at", models.DateTimeField(blank=True, null=True)),
                ("revoked_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "account",
                    models.ForeignKey(
                        to="webhooks.account",
                        related_name="invitations",
                        on_delete=django.db.models.deletion.CASCADE,
                    ),
                ),
                (
                    "invited_by",
                    models.ForeignKey(
                        to=settings.AUTH_USER_MODEL,
                        related_name="sent_webhook_invites",
                        on_delete=django.db.models.deletion.PROTECT,
                    ),
                ),
            ],
            options={
                "indexes": [
                    models.Index(
                        fields=["account", "email"], name="ctl_invite_account_email_idx"
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="UserMFA",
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
                ("encrypted_secret", models.TextField()),
                ("confirmed_at", models.DateTimeField(blank=True, null=True)),
                ("last_counter", models.BigIntegerField(default=-1)),
                ("recovery_digests", models.JSONField(default=list)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "user",
                    models.OneToOneField(
                        to=settings.AUTH_USER_MODEL,
                        related_name="webhook_mfa",
                        on_delete=django.db.models.deletion.CASCADE,
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="WorkspaceAuditEvent",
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
                ("action", models.CharField(max_length=80)),
                ("subject", models.CharField(max_length=255, blank=True)),
                ("metadata", models.JSONField(default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "account",
                    models.ForeignKey(
                        to="webhooks.account",
                        related_name="security_events",
                        on_delete=django.db.models.deletion.PROTECT,
                    ),
                ),
                (
                    "actor",
                    models.ForeignKey(
                        to=settings.AUTH_USER_MODEL,
                        related_name="webhook_security_events",
                        on_delete=django.db.models.deletion.SET_NULL,
                        null=True,
                        blank=True,
                    ),
                ),
            ],
            options={
                "indexes": [
                    models.Index(
                        fields=["account", "-created_at"],
                        name="ctl_workspace_audit_recent",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="BillingRecord",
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
                (
                    "provider",
                    models.CharField(
                        max_length=20,
                        choices=[
                            ("direct", "Direct"),
                            ("rapidapi", "RapidAPI"),
                            ("jojapi", "JoJ API"),
                        ],
                    ),
                ),
                ("external_id", models.CharField(max_length=255)),
                ("plan_code", models.CharField(max_length=80, blank=True)),
                ("amount_minor", models.PositiveBigIntegerField()),
                ("currency", models.CharField(max_length=3)),
                (
                    "status",
                    models.CharField(
                        max_length=20,
                        choices=[
                            ("pending", "Pending"),
                            ("succeeded", "Succeeded"),
                            ("failed", "Failed"),
                            ("refunded", "Refunded"),
                        ],
                    ),
                ),
                ("occurred_at", models.DateTimeField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "subscription",
                    models.ForeignKey(
                        to="controlplane.projectsubscription",
                        related_name="billing_records",
                        on_delete=django.db.models.deletion.PROTECT,
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("provider", "external_id"),
                        name="uniq_ctl_billing_provider_ref",
                    ),
                ],
            },
        ),
    ]
