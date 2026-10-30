import uuid

import django.db.models.deletion
from django.db import migrations, models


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
        migrations.AddIndex(
            model_name="incomingmessage",
            index=models.Index(fields=["created_at"], name="ing_msg_created"),
        ),
        migrations.CreateModel(
            name="IncomingReceipt",
            fields=[
                ("id", models.UUIDField(
                    primary_key=True, default=uuid.uuid4, editable=False, serialize=False
                )),
                ("external_id", models.CharField(max_length=255)),
                ("content_hash", models.CharField(max_length=64)),
                ("original_message_id", models.UUIDField()),
                ("route_count", models.PositiveIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("source", models.ForeignKey(
                    to="ingress.incomingsource",
                    related_name="receipts",
                    on_delete=django.db.models.deletion.PROTECT,
                )),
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
            index=models.Index(fields=["source", "created_at"], name="ing_rcpt_src_created"),
        ),
        migrations.AddIndex(
            model_name="incomingreceipt",
            index=models.Index(fields=["created_at"], name="ing_rcpt_created"),
        ),
    ]
