"""Permit the exact Custom plan in runtime readback; never activate authority."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("destinations", "0005_mtls_canonical_enterprise_contract")]
    operations = [
        migrations.AlterField(
            model_name="projectreplayruntime",
            name="plan",
            field=models.CharField(max_length=6),
        ),
        migrations.AddField(
            model_name="projectreplayruntime",
            name="versioned_target_id",
            field=models.UUIDField(null=True),
        ),
        migrations.AddField(
            model_name="projectreplayruntime",
            name="versioned_generation",
            field=models.PositiveBigIntegerField(null=True),
        ),
        migrations.AddField(
            model_name="projectreplayruntime",
            name="versioned_manifest_digest",
            field=models.CharField(max_length=64, null=True),
        ),
        migrations.AddConstraint(
            model_name="projectreplayruntime",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(
                        versioned_target_id__isnull=True,
                        versioned_generation__isnull=True,
                        versioned_manifest_digest__isnull=True,
                    )
                    | models.Q(
                        versioned_target_id__isnull=False,
                        versioned_generation__isnull=False,
                        versioned_manifest_digest__isnull=False,
                        versioned_manifest_digest__regex=r"^[a-f0-9]{64}$",
                    )
                ),
                name="replay_versioned_readback_identity",
            ),
        ),
    ]
