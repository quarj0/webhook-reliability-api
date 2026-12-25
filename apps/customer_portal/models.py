"""Merchant-authorized customer portal grants; never project or account credentials."""

import uuid

from django.db import models


class PortalConfig(models.Model):
    project = models.OneToOneField("webhooks.Project", on_delete=models.CASCADE)
    brand_name = models.CharField(max_length=120)
    accent_color = models.CharField(max_length=7)
    origins = models.JSONField(default=list)
    event_types = models.JSONField(default=list)


class PortalBinding(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    config = models.ForeignKey(PortalConfig, on_delete=models.CASCADE)
    # Retain exclusive assignment even after revocation; no recycling history.
    endpoint = models.OneToOneField("webhooks.Endpoint", on_delete=models.CASCADE)
    customer_reference = models.CharField(max_length=128)
    receiver_origins = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True)


class PortalSubscription(models.Model):
    binding = models.ForeignKey(
        PortalBinding, on_delete=models.CASCADE, related_name="subscription_rows"
    )
    event_type = models.CharField(max_length=160, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["binding", "event_type"], name="portal_subscription_type"
            )
        ]


class PortalSession(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    binding = models.ForeignKey(PortalBinding, on_delete=models.CASCADE)
    issuer = models.ForeignKey("controlplane.ControlToken", on_delete=models.CASCADE)
    token_digest = models.CharField(max_length=64, unique=True, editable=False)
    origin = models.CharField(max_length=255)
    scopes = models.JSONField(default=list)
    expires_at = models.DateTimeField(db_index=True)
    revoked_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)


class PortalReplay(models.Model):
    binding = models.ForeignKey(PortalBinding, on_delete=models.CASCADE)
    request_id = models.UUIDField()
    source_id = models.UUIDField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["binding", "request_id"], name="portal_replay_request")
        ]


class PortalLogo(models.Model):
    """At most one small canonical logo per exact workspace."""

    account = models.OneToOneField(
        "webhooks.Account", on_delete=models.CASCADE, primary_key=True, related_name="+"
    )
    revision = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    png = models.BinaryField(max_length=262144, editable=False)
    width = models.PositiveSmallIntegerField()
    height = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(width__gte=1, width__lte=512, height__gte=1, height__lte=512),
                name="portal_logo_dimensions",
            ),
            models.CheckConstraint(
                condition=(
                    models.lookups.GreaterThan(models.functions.Length("png"), models.Value(0))
                    & models.lookups.LessThanOrEqual(
                        models.functions.Length("png"), models.Value(262144)
                    )
                ),
                name="portal_logo_byte_limit",
            ),
        ]


# Domain models are separate from branding/config data but share this app.
from .domain_models import (  # noqa: E402,F401
    PortalDomain,
    PortalDomainBudget,
    PortalDomainHostingEntitlement,
    PortalDomainSession,
)
