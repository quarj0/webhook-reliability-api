import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [("webhooks", "0005_event_due_reconciliation_index")]

    operations = [
        migrations.CreateModel(
            name="IncomingSource",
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
                    "provider",
                    models.CharField(
                        max_length=20,
                        choices=[
                            ("custom", "Custom HMAC SHA-256"),
                            ("paystack", "Paystack HMAC SHA-512"),
                            ("github", "GitHub HMAC SHA-256"),
                            ("stripe", "Stripe signed timestamp"),
                        ],
                    ),
                ),
                (
                    "routing",
                    models.CharField(
                        max_length=20,
                        default="rules",
                        choices=[
                            ("rules", "Event subscriptions"),
                            ("reference", "Trusted reference bindings"),
                        ],
                    ),
                ),
                ("signing_secret", models.CharField(max_length=255)),
                ("is_active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "project",
                    models.ForeignKey(
                        to="webhooks.project",
                        related_name="incoming_sources",
                        on_delete=django.db.models.deletion.PROTECT,
                    ),
                ),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.CreateModel(
            name="EventRoute",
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
                ("event_pattern", models.CharField(max_length=160, default="*")),
                ("match_path", models.CharField(max_length=160, blank=True)),
                ("match_value", models.CharField(max_length=255, blank=True)),
                ("is_active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "endpoint",
                    models.ForeignKey(
                        to="webhooks.endpoint",
                        related_name="incoming_routes",
                        on_delete=django.db.models.deletion.PROTECT,
                    ),
                ),
                (
                    "source",
                    models.ForeignKey(
                        to="ingress.incomingsource",
                        related_name="routes",
                        on_delete=django.db.models.deletion.CASCADE,
                    ),
                ),
            ],
            options={"ordering": ["created_at"]},
        ),
        migrations.CreateModel(
            name="ReferenceBinding",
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
                ("reference", models.CharField(max_length=255)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "endpoint",
                    models.ForeignKey(
                        to="webhooks.endpoint",
                        related_name="reference_bindings",
                        on_delete=django.db.models.deletion.PROTECT,
                    ),
                ),
                (
                    "source",
                    models.ForeignKey(
                        to="ingress.incomingsource",
                        related_name="bindings",
                        on_delete=django.db.models.deletion.CASCADE,
                    ),
                ),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.CreateModel(
            name="IncomingMessage",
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
                ("external_id", models.CharField(max_length=255)),
                ("event_type", models.CharField(max_length=160)),
                ("reference", models.CharField(max_length=255, blank=True)),
                ("payload", models.JSONField()),
                ("content_hash", models.CharField(max_length=64)),
                ("route_count", models.PositiveIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "source",
                    models.ForeignKey(
                        to="ingress.incomingsource",
                        related_name="messages",
                        on_delete=django.db.models.deletion.PROTECT,
                    ),
                ),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.CreateModel(
            name="IncomingDelivery",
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
                (
                    "event",
                    models.OneToOneField(
                        to="webhooks.event",
                        related_name="inbound_delivery",
                        on_delete=django.db.models.deletion.CASCADE,
                    ),
                ),
                (
                    "message",
                    models.ForeignKey(
                        to="ingress.incomingmessage",
                        related_name="deliveries",
                        on_delete=django.db.models.deletion.CASCADE,
                    ),
                ),
            ],
        ),
        migrations.AddIndex(
            model_name="incomingsource",
            index=models.Index(
                fields=["project", "created_at"], name="ing_src_project_created"
            ),
        ),
        migrations.AddIndex(
            model_name="incomingmessage",
            index=models.Index(
                fields=["source", "created_at"], name="ing_msg_source_created"
            ),
        ),
        migrations.AddConstraint(
            model_name="eventroute",
            constraint=models.UniqueConstraint(
                fields=(
                    "source",
                    "endpoint",
                    "event_pattern",
                    "match_path",
                    "match_value",
                ),
                name="uniq_ing_route_selector",
            ),
        ),
        migrations.AddConstraint(
            model_name="referencebinding",
            constraint=models.UniqueConstraint(
                fields=("source", "reference"), name="uniq_ing_source_reference"
            ),
        ),
        migrations.AddConstraint(
            model_name="incomingmessage",
            constraint=models.UniqueConstraint(
                fields=("source", "external_id"), name="uniq_ing_source_event"
            ),
        ),
        migrations.AddConstraint(
            model_name="incomingdelivery",
            constraint=models.UniqueConstraint(
                fields=("message", "event"), name="uniq_ing_msg_delivery"
            ),
        ),
    ]
