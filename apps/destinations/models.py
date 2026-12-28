"""Scoped destination credential and runtime readback state."""

import uuid

from django.db import models

from apps.webhooks.models import Endpoint, Project


class ProjectReplayRuntime(models.Model):
    project = models.OneToOneField(
        "webhooks.Project", primary_key=True, on_delete=models.CASCADE,
    )
    handoff_epoch = models.UUIDField()
    plan = models.CharField(max_length=6)
    verified_until = models.DateTimeField()
    # Only saved preference identities, never sealed receiver configuration.
    policies = models.JSONField(default=dict)
    versioned_target_id = models.UUIDField(null=True)
    versioned_generation = models.PositiveBigIntegerField(null=True)
    versioned_manifest_digest = models.CharField(max_length=64, null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(versioned_target_id__isnull=True, versioned_generation__isnull=True,
                             versioned_manifest_digest__isnull=True)
                    | models.Q(
                        versioned_target_id__isnull=False,versioned_generation__isnull=False,
                        versioned_manifest_digest__isnull=False,
                        versioned_manifest_digest__regex=r"^[a-f0-9]{64}$",
                    )
                ),
                name="replay_versioned_readback_identity",
            ),
        ]


class ProjectMTLSEntitlement(models.Model):
    """Historical project runtime configuration, never commercial entitlement.

    Existing rows are retained for staging audit and revocation; only the
    canonical paid-plan authority or approved agreement can authorize preparation.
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
    paid_subscription = models.ForeignKey(
        "controlplane.ProjectSubscription", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="+",
    )
    paid_security_epoch = models.UUIDField(null=True, blank=True, editable=False)
    versioned_purchase = models.ForeignKey(
        "billing.EventPlanPurchase", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="+",
    )
    versioned_activation_digest = models.CharField(
        max_length=64, null=True, blank=True, editable=False,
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
                condition=(
                    (
                        models.Q(
                            versioned_purchase__isnull=True,
                            versioned_activation_digest__isnull=True,
                        )
                        & (
                            models.Q(
                                paid_subscription__isnull=True, paid_security_epoch__isnull=True,
                            )
                            | models.Q(
                                enterprise_contract__isnull=True, paid_security_epoch__isnull=False,
                            )
                        )
                    )
                    | models.Q(
                        enterprise_contract__isnull=True, paid_subscription__isnull=True,
                        paid_security_epoch__isnull=True, versioned_activation_digest__isnull=False,
                        versioned_activation_digest__regex=r"^[a-f0-9]{64}$",
                    )
                ),
                name="mtls_outbound_authority_binding",
            ),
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
    paid_subscription = models.ForeignKey(
        "controlplane.ProjectSubscription", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="+",
    )
    paid_security_epoch = models.UUIDField(null=True, blank=True, editable=False)
    versioned_purchase = models.ForeignKey(
        "billing.EventPlanPurchase", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="+",
    )
    versioned_activation_digest = models.CharField(
        max_length=64, null=True, blank=True, editable=False,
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
                condition=(
                    (
                        models.Q(
                            versioned_purchase__isnull=True,
                            versioned_activation_digest__isnull=True,
                        )
                        & (
                            models.Q(
                                paid_subscription__isnull=True, paid_security_epoch__isnull=True,
                            )
                            | models.Q(
                                enterprise_contract__isnull=True, paid_security_epoch__isnull=False,
                            )
                        )
                    )
                    | models.Q(
                        enterprise_contract__isnull=True, paid_subscription__isnull=True,
                        paid_security_epoch__isnull=True, versioned_activation_digest__isnull=False,
                        versioned_activation_digest__regex=r"^[a-f0-9]{64}$",
                    )
                ),
                name="mtls_inbound_authority_binding",
            ),
            models.CheckConstraint(
                condition=~models.Q(external_digest=models.F("internal_digest")),
                name="mtls_inbound_key_audiences",
            ),
            models.CheckConstraint(
                condition=models.Q(expires_at__lte=models.F("certificate_expires_at")),
                name="mtls_inbound_certificate_expiry",
            ),
        ]


class StudioVerifier(models.Model):
    """Public verification material for the private dashboard listener."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    public_key = models.BinaryField(max_length=32)


class VersionedControlVerifier(models.Model):
    """Public verifier for purpose-scoped same-database dashboard commands."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    public_key = models.BinaryField(max_length=32)


class PortalBrand(models.Model):
    workspace = models.OneToOneField("webhooks.Account", on_delete=models.CASCADE)
    name = models.CharField(max_length=64)
    accent = models.CharField(max_length=7)
    logo = models.TextField(blank=True)
    hostname = models.CharField(max_length=245, blank=True)
    challenge = models.UUIDField(default=uuid.uuid4)
    verified_until = models.DateTimeField(null=True)


class PortalSession(models.Model):
    """At most one short-lived customer delegation per destination."""
    destination = models.OneToOneField(Endpoint, on_delete=models.CASCADE)
    issuer = models.ForeignKey("controlplane.ControlToken", on_delete=models.CASCADE)
    digest = models.CharField(max_length=64, unique=True)
    scope_digest = models.CharField(max_length=64)
    route_ids = models.JSONField(default=list)
    expires_at = models.DateTimeField()
    test_id = models.UUIDField(default=uuid.uuid4)
    test_receipt = models.UUIDField(null=True)


class VersionedMTLSRuntimeHealth(models.Model):
    """Signed current edge-instance and exact role round-trip evidence."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    target_id = models.UUIDField()
    runtime_manifest_digest = models.CharField(max_length=64)
    instance = models.CharField(max_length=64)
    command = models.BinaryField(max_length=1024)
    receipt = models.BinaryField(max_length=1024)
    signature = models.BinaryField(max_length=64)
    observed_at = models.DateTimeField()
    expires_at = models.DateTimeField()
