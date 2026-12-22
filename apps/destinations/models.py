"""Scoped destination credential and runtime readback state."""

import uuid

from django.conf import settings
from django.db import models

from apps.webhooks.models import Endpoint, Project


class ProjectReplayRuntime(models.Model):
    project = models.OneToOneField(
        "webhooks.Project", primary_key=True, on_delete=models.CASCADE,
    )
    handoff_epoch = models.UUIDField()
    plan = models.CharField(max_length=4)
    verified_until = models.DateTimeField()
    # Only saved preference identities, never sealed receiver configuration.
    policies = models.JSONField(default=dict)


class ProjectMTLSEntitlement(models.Model):
    """Historical project runtime configuration, never commercial entitlement.

    Existing rows are retained for staging audit and revocation; only the
    canonical billing Enterprise agreement can authorize mTLS preparation.
    """

    project = models.OneToOneField(
        Project,
        primary_key=True,
        on_delete=models.CASCADE,
        related_name="mtls_entitlement",
    )
    account = models.ForeignKey(
        "webhooks.Account",
        on_delete=models.CASCADE,
        related_name="+",
    )
    environment = models.CharField(
        max_length=10,
        choices=Project.Environment.choices,
        editable=False,
    )
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    runtime_inbound = models.BooleanField(default=False)
    runtime_outbound = models.BooleanField(default=False)


class EndpointMTLSCredential(models.Model):
    """Encrypted, prepared client identity; not a live authentication mode yet."""

    endpoint = models.OneToOneField(
        Endpoint,
        primary_key=True,
        on_delete=models.CASCADE,
        related_name="mtls_credential",
    )
    enterprise_contract = models.ForeignKey(
        "billing.WorkspaceEnterpriseContract", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="+",
    )
    generation = models.UUIDField(default=uuid.uuid4, editable=False)
    certificate_fingerprint = models.CharField(max_length=64, editable=False)
    receiver_url_digest = models.CharField(max_length=64, editable=False)
    valid_from = models.DateTimeField()
    valid_until = models.DateTimeField()
    credential_ciphertext = models.TextField(editable=False)
    revoked_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Never clear on rotation, revocation or entitlement expiry.
    required_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(valid_until__gt=models.F("valid_from")),
                name="ingress_mtls_credential_validity",
            ),
            models.CheckConstraint(
                condition=(models.Q(revoked_at__isnull=True) & ~models.Q(credential_ciphertext=""))
                | (models.Q(revoked_at__isnull=False) & models.Q(credential_ciphertext="")),
                name="ingress_mtls_credential_revocation",
            ),
        ]


class InboundMTLSCredential(models.Model):
    """Prepared project-bound external mTLS token and independent internal digest."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="inbound_mtls_keys")
    account = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE, related_name="+")
    environment = models.CharField(max_length=10, choices=Project.Environment.choices)
    name = models.CharField(max_length=100)
    enterprise_contract = models.ForeignKey(
        "billing.WorkspaceEnterpriseContract", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="+",
    )
    generation = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    external_digest = models.CharField(max_length=64, unique=True, editable=False)
    internal_digest = models.CharField(max_length=64, unique=True, editable=False)
    masked_key = models.CharField(max_length=32, editable=False)
    certificate_fingerprint = models.CharField(max_length=64, editable=False)
    certificate_expires_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(external_digest=models.F("internal_digest")),
                name="mtls_inbound_key_audiences",
            ),
            models.CheckConstraint(
                condition=models.Q(expires_at__lte=models.F("certificate_expires_at")),
                name="mtls_inbound_certificate_expiry",
            ),
        ]


class DestinationDispatchPolicy(models.Model):
    """Desired Go dispatch policy; a saved row is not an application receipt."""

    endpoint = models.OneToOneField(
        Endpoint, primary_key=True, on_delete=models.CASCADE, related_name="dispatch_policy",
    )
    revision = models.PositiveBigIntegerField()
    desired = models.JSONField()
    applied_revision = models.PositiveBigIntegerField(null=True, editable=False)
    applied_handoff = models.UUIDField(null=True, editable=False)
    applied_policy = models.JSONField(null=True, editable=False)
    applied_until = models.DateTimeField(null=True, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=models.Q(revision__gt=0), name="dispatch_policy_positive_revision",
        )]


class ReceiverDispositionIntent(models.Model):
    """Explicit disposition, waiting for the existing scoped Go publisher."""

    endpoint = models.ForeignKey(Endpoint, on_delete=models.CASCADE, related_name="+")
    event_id = models.UUIDField()
    request_id = models.UUIDField()
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+",
    )
    token = models.ForeignKey(
        "controlplane.ControlToken", on_delete=models.SET_NULL, null=True, related_name="+",
    )
    handoff_epoch = models.UUIDField()
    receiver_generation = models.PositiveBigIntegerField()
    receiver_digest = models.BinaryField(max_length=32, editable=False)
    receiver_auth = models.CharField(max_length=8, editable=False)
    action = models.CharField(
        max_length=8, choices=[("retarget", "Retarget"), ("discard", "Discard")],
    )
    state = models.CharField(max_length=8, default="pending", editable=False)
    reason = models.CharField(max_length=32, blank=True, default="", editable=False)
    expires_at = models.DateTimeField()
    check_after = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["endpoint", "event_id", "request_id"],
                name="unique_receiver_disposition_intent",
            ),
            models.CheckConstraint(
                condition=models.Q(receiver_generation__gt=0, action__in=["retarget", "discard"],
                                   state__in=["pending", "applied", "rejected"]),
                name="valid_receiver_disposition_intent",
            ),
        ]
        indexes = [
            models.Index(fields=["state", "check_after"], name="receiver_disposition_due_idx"),
        ]
