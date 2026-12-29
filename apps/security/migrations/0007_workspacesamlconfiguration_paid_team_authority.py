"""Bind Team SAML trust to the exact uninterrupted paid subscription generation."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("controlplane", "0017_projectsubscription_security_entitlement_epoch"),
        ("security", "0006_workspacesamlconfiguration_enterprise_contract"),
    ]
    operations = [
        migrations.AddField(
            model_name="workspacesamlconfiguration",
            name="team_subscription_epoch",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="workspacesamlconfiguration",
            name="team_subscription_id",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.AddConstraint(
            model_name="workspacesamlconfiguration",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    team_subscription_epoch__isnull=True, team_subscription_id__isnull=True,
                ) | models.Q(
                    enterprise_contract__isnull=True,
                    team_subscription_epoch__isnull=False, team_subscription_id__isnull=False,
                ),
                name="saml_single_security_authority",
            ),
        ),
    ]
