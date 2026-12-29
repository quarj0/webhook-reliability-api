from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("support", "0014_explicit_human_handoff"),
    ]
    operations = [
        migrations.AlterField(
            model_name="supportticket", name="transcript_shared",
            field=models.BooleanField(default=True, db_default=True),
        ),
    ]
