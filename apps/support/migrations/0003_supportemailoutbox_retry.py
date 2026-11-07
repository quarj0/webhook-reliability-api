import django.utils.timezone

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("support", "0002_supportactionapproval"),
    ]

    operations = [
        migrations.AddField(
            model_name="supportemailoutbox",
            name="attempt_count",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="supportemailoutbox",
            name="next_attempt_at",
            field=models.DateTimeField(default=django.utils.timezone.now),
        ),
        migrations.AddField(
            model_name="supportemailoutbox",
            name="failed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
