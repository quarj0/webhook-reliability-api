"""Dormant workspace SAML setup state. This is not a login provider."""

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
    updated_at = models.DateTimeField(auto_now=True)
