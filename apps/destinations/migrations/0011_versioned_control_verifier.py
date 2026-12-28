"""Dedicated public verifier for same-database dashboard commands."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("destinations", "0010_join_portal_versioned_paid_mtls"),
    ]
    operations = [
        migrations.CreateModel(
            name="VersionedControlVerifier",
            fields=[
                ("id", models.PositiveSmallIntegerField(
                    primary_key=True, default=1, editable=False, serialize=False,
                )),
                ("public_key", models.BinaryField(max_length=32)),
            ],
        ),
    ]
