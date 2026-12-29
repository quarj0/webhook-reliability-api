import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("support", "0013_recovery_unverified_hold"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.AddField(
            model_name="supportticket",
            name="transcript_shared",
            field=models.BooleanField(default=True),
        ),
        migrations.CreateModel(
            name="SupportHandoffReceipt",
            fields=[
                ("id", models.BigAutoField(
                    auto_created=True, primary_key=True, serialize=False, verbose_name="ID",
                )),
                ("request_id", models.UUIDField()),
                ("requested_conversation_id", models.UUIDField(null=True)),
                ("ticket", models.ForeignKey(
                    null=True, on_delete=django.db.models.deletion.CASCADE,
                    to="support.supportticket",
                )),
                ("user", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={"constraints": [
                models.UniqueConstraint(
                    fields=("user", "request_id"), name="support_handoff_request_per_user",
                ),
            ]},
        ),
    ]
