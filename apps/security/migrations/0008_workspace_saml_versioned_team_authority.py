"""Bind SAML trust to an exact activated versioned Team purchase."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("security", "0007_workspacesamlconfiguration_paid_team_authority"),
    ]
    operations = [
        migrations.AddField(
            model_name="workspacesamlconfiguration",
            name="versioned_team_purchase_id",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="workspacesamlconfiguration",
            name="versioned_team_activation_digest",
            field=models.CharField(blank=True, editable=False, max_length=64, null=True),
        ),
        migrations.AddConstraint(
            model_name="workspacesamlconfiguration",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    versioned_team_purchase_id__isnull=True,
                    versioned_team_activation_digest__isnull=True,
                ) | models.Q(
                    enterprise_contract__isnull=True,
                    team_subscription_id__isnull=True, team_subscription_epoch__isnull=True,
                    versioned_team_purchase_id__isnull=False,
                    versioned_team_activation_digest__isnull=False,
                    versioned_team_activation_digest__regex=r"^[a-f0-9]{64}$",
                ),
                name="saml_single_versioned_security_authority",
            ),
        ),
    ]
