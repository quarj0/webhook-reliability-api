from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("support", "0013_recovery_unverified_hold")]
    operations = [
        migrations.AddField(
            model_name="supportconversation",
            name="first_handoff_request_id",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="supportconversation",
            constraint=models.UniqueConstraint(
                fields=("user", "first_handoff_request_id"),
                name="support_first_handoff_per_user",
            ),
        ),
        migrations.AddField(
            model_name="supportticket",
            name="transcript_shared",
            field=models.BooleanField(default=True),
        ),
    ]
