from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("support", "0009_ticket_attachment_scope")]
    operations = [
        migrations.AddField(
            model_name="supportticket", name="resolution_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="supportticket", name="recovery_state",
            field=models.CharField(blank=True, default="", max_length=20),
        ),
    ]
