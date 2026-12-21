"""Dormant workspace SAML setup state. This is not a login provider."""

import uuid

from django.db import models

from apps.webhooks.models import Account


class WorkspaceSAMLConfiguration(models.Model):
    """A single, operator-entitled SAML configuration draft per workspace."""

    account = models.OneToOneField(
        Account,
        on_delete=models.CASCADE,
        related_name="saml_configuration",
    )
    # No customer request may set or extend this entitlement; until a canonical
    # custom contract model exists, only a reviewed operator grant can do so.
    contract_expires_at = models.DateTimeField(null=True, blank=True)
    idp_entity_id = models.CharField(max_length=1024, blank=True)
    idp_sso_url = models.URLField(max_length=2048, blank=True)
    # Pinned PUBLIC X.509 signing certificate, not an IdP private key. Kept
    # server-side; API summaries expose only the fingerprint and validity.
    idp_signing_certificate = models.TextField(blank=True)
    certificate_sha256 = models.CharField(max_length=64, blank=True)
    certificate_expires_at = models.DateTimeField(null=True, blank=True)
    # Rotation, revocation and reconfiguration invalidate old browser proofs,
    # member bindings and tokens even if the old values are restored.
    revision = models.UUIDField(default=uuid.uuid4, db_default=uuid.UUID(int=0), editable=False)
    updated_at = models.DateTimeField(auto_now=True)


class WorkspaceSAMLBinding(models.Model):
    """Explicit persistent NameID assigned to an existing exact membership."""

    membership = models.OneToOneField(
        "controlplane.AccountMembership",
        on_delete=models.CASCADE,
        related_name="saml_binding",
    )
    configuration = models.ForeignKey(
        WorkspaceSAMLConfiguration,
        on_delete=models.CASCADE,
        related_name="bindings",
    )
    configuration_revision = models.UUIDField()
    trust_updated_at = models.DateTimeField()
    subject_digest = models.CharField(max_length=64)
    # Changing/removing a membership invalidates its existing binding.
    membership_updated_at = models.DateTimeField()
    invalidated_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["configuration", "subject_digest"],
                name="uniq_saml_config_subject",
            ),
        ]


class WorkspaceSAMLTransaction(models.Model):
    configuration = models.ForeignKey(WorkspaceSAMLConfiguration, on_delete=models.CASCADE)
    configuration_revision = models.UUIDField()
    trust_updated_at = models.DateTimeField()
    relay_digest = models.CharField(max_length=64, unique=True)
    browser_digest = models.CharField(max_length=64)
    request_id = models.CharField(max_length=256, unique=True)
    expires_at = models.DateTimeField(db_index=True)
    consumed_at = models.DateTimeField(null=True)


class WorkspaceSAMLReplayReceipt(models.Model):
    configuration = models.ForeignKey(WorkspaceSAMLConfiguration, on_delete=models.CASCADE)
    # Both assertion and response IDs are consumed, scoped to the workspace.
    identifier_digest = models.CharField(max_length=64)
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["configuration", "identifier_digest"],
                name="uniq_saml_identifier_receipt",
            ),
        ]


class WorkspaceSAMLHandoff(models.Model):
    binding = models.ForeignKey(WorkspaceSAMLBinding, on_delete=models.CASCADE)
    configuration_revision = models.UUIDField()
    challenge_digest = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField(db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    consumed_at = models.DateTimeField(null=True)


class WorkspaceSAMLSession(models.Model):
    # Legacy code does not recognize the distinct whrsam_ prefix, hence a
    # rolling deploy cannot accidentally interpret it as a global token.
    token = models.OneToOneField(
        "controlplane.ControlToken",
        on_delete=models.CASCADE,
        related_name="saml_scope",
    )
    binding = models.ForeignKey(WorkspaceSAMLBinding, on_delete=models.CASCADE)
    configuration_revision = models.UUIDField()
