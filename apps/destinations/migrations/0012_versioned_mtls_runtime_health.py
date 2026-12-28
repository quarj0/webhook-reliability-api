"""Persist only bounded signed operational mTLS readiness observations."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("destinations", "0011_versioned_control_verifier"),
    ]
    operations = [
        migrations.CreateModel(
            name="VersionedMTLSRuntimeHealth",
            fields=[
                ("id", models.PositiveSmallIntegerField(
                    primary_key=True, default=1, editable=False, serialize=False,
                )),
                ("target_id", models.UUIDField()),
                ("runtime_manifest_digest", models.CharField(max_length=64)),
                ("instance", models.CharField(max_length=64)),
                ("command", models.BinaryField(max_length=1024)),
                ("receipt", models.BinaryField(max_length=1024)),
                ("signature", models.BinaryField(max_length=64)),
                ("observed_at", models.DateTimeField()),
                ("expires_at", models.DateTimeField()),
            ],
        ),
    ]
