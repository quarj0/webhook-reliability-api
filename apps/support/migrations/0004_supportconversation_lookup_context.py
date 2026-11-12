from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("support", "0003_supportemailoutbox_retry"),
    ]

    operations = [
        migrations.AddField(
            model_name="supportconversation",
            name="lookup_context",
            field=models.JSONField(default=dict, blank=True),
        ),
    ]
