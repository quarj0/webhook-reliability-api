import uuid

import django.db.models.deletion
from django.db import migrations, models


def encrypt_legacy_source_credentials(apps, schema_editor):
    """Never leave provider secrets in plaintext after migration from v1 staging."""
    Source = apps.get_model("ingress", "IncomingSource")
    from apps.ingress.secrets import PREFIX, encrypt_secret

    for source in Source.objects.all().iterator(chunk_size=500):
        if not source.signing_secret:
            continue
        # A legacy plaintext credential might itself start with "enc:v1:".
        # Only authenticated decryption proves it was actually encrypted.
        if source.signing_secret.startswith(PREFIX):
            from apps.ingress.secrets import decrypt_secret

            try:
                decrypt_secret(source.signing_secret, source.pk)
            except ValueError:
                pass
            else:
                continue
        ciphertext = encrypt_secret(source.signing_secret, source.pk)
        Source.objects.filter(pk=source.pk).update(signing_secret=ciphertext)


def backfill_incoming_replay_receipts(apps, schema_editor):
    """Preserve idempotency for every message accepted before receipt migration."""
    Message = apps.get_model("ingress", "IncomingMessage")
    Receipt = apps.get_model("ingress", "IncomingReceipt")
    db = schema_editor.connection.alias
    for message in Message.objects.using(db).all().iterator(chunk_size=500):
        Receipt.objects.using(db).get_or_create(
            source_id=message.source_id,
            external_id=message.external_id,
            defaults={
                "original_message_id": message.pk,
                "content_hash": message.content_hash,
                "route_count": message.route_count,
            },
        )


def backfill_existing_delivery_receipts(apps, schema_editor):
    """Preserve recipient history if initial ingress migration was used in staging."""
    Delivery = apps.get_model("ingress", "IncomingDelivery")
    RouteReceipt = apps.get_model("ingress", "IncomingRouteReceipt")
    for delivery in Delivery.objects.select_related("event").iterator(chunk_size=500):
        RouteReceipt.objects.get_or_create(
            message_id=delivery.message_id,
            endpoint_id=delivery.event.endpoint_id,
        )


class Migration(migrations.Migration):
    dependencies = [("ingress", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="incomingsource",
            name="reference_path",
            field=models.CharField(max_length=160, blank=True, default=""),
        ),
        migrations.AlterField(
            model_name="incomingsource",
            name="signing_secret",
            field=models.CharField(max_length=1024),
        ),
        migrations.RunPython(
            encrypt_legacy_source_credentials, migrations.RunPython.noop
        ),
        migrations.AddIndex(
            model_name="incomingmessage",
            index=models.Index(fields=["created_at"], name="ing_msg_created"),
        ),
        migrations.CreateModel(
            name="IncomingReceipt",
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
                ("content_hash", models.CharField(max_length=64)),
                ("original_message_id", models.UUIDField()),
                ("route_count", models.PositiveIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "source",
                    models.ForeignKey(
                        to="ingress.incomingsource",
                        related_name="receipts",
                        on_delete=django.db.models.deletion.PROTECT,
                    ),
                ),
            ],
        ),
        migrations.AddConstraint(
            model_name="incomingreceipt",
            constraint=models.UniqueConstraint(
                fields=("source", "external_id"), name="uniq_ing_receipt_event"
            ),
        ),
        migrations.AddIndex(
            model_name="incomingreceipt",
            index=models.Index(
                fields=["source", "created_at"], name="ing_rcpt_src_created"
            ),
        ),
        migrations.AddIndex(
            model_name="incomingreceipt",
            index=models.Index(fields=["created_at"], name="ing_rcpt_created"),
        ),
        migrations.RunPython(
            backfill_incoming_replay_receipts, migrations.RunPython.noop
        ),
        migrations.CreateModel(
            name="IncomingRouteReceipt",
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
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "message",
                    models.ForeignKey(
                        to="ingress.incomingmessage",
                        related_name="route_receipts",
                        on_delete=django.db.models.deletion.CASCADE,
                    ),
                ),
                (
                    "endpoint",
                    models.ForeignKey(
                        to="webhooks.endpoint",
                        related_name="incoming_route_receipts",
                        on_delete=django.db.models.deletion.PROTECT,
                    ),
                ),
            ],
        ),
        migrations.AddConstraint(
            model_name="incomingroutereceipt",
            constraint=models.UniqueConstraint(
                fields=("message", "endpoint"), name="uniq_ing_msg_endpoint"
            ),
        ),
        migrations.RunPython(
            backfill_existing_delivery_receipts, migrations.RunPython.noop
        ),
    ]
