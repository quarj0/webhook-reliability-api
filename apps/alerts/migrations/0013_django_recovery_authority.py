import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("alerts", "0012_django_recovery_observations")]

    operations = [
        migrations.CreateModel(
            name="DjangoRecoveryAuthority",
            fields=[
                ("project", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE, primary_key=True,
                    serialize=False, to="webhooks.project",
                )),
                ("generation", models.UUIDField(default=uuid.uuid4, editable=False)),
                ("enabled", models.BooleanField(default=False)),
            ],
        ),
        migrations.AddField(
            model_name="djangodestinationrecoverystate",
            name="authority_generation",
            field=models.UUIDField(null=True),
        ),
        migrations.AddField(
            model_name="djangodestinationrecoverynotice",
            name="authority_generation",
            field=models.UUIDField(null=True),
        ),
    ]
