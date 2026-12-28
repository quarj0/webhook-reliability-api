"""Dormant workspace SAML setup state. This is not a login provider."""

import uuid

from django.conf import settings
from django.db import models

from apps.webhooks.models import Account


class WorkspaceSAMLConfiguration(models.Model):
    """A single owner-managed IdP bound to the actual uninterrupted commercial authority."""

    account = models.OneToOneField(
        Account,
        on_delete=models.CASCADE,
        related_name="saml_configuration",
    )
    # Old pilot grants are never accepted as commercial entitlement. Retain a
    # null legacy column for mixed-version compatibility and old audit context.
    contract_expires_at = models.DateTimeField(null=True, blank=True)
    enterprise_contract = models.ForeignKey(
        "billing.WorkspaceEnterpriseContract", on_delete=models.SET_NULL, null=True, blank=True,
    )
    # Immutable source identity, not a new commercial agreement. Keep the old
    # identity if its paid subscription is removed so trust cannot reattach to
    # a different subscription (or a recreated row with a new generation).
    team_subscription_id = models.UUIDField(null=True, blank=True, editable=False)
    team_subscription_epoch = models.UUIDField(null=True, blank=True, editable=False)
    versioned_team_purchase_id = models.UUIDField(null=True, blank=True, editable=False)
    versioned_team_activation_digest = models.CharField(
        max_length=64, null=True, blank=True, editable=False,
    )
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

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(contract_expires_at__isnull=True),
                name="saml_legacy_pilot_entitlement_retired",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    team_subscription_id__isnull=True, team_subscription_epoch__isnull=True,
                ) | models.Q(
                    enterprise_contract__isnull=True,
                    team_subscription_id__isnull=False, team_subscription_epoch__isnull=False,
                ),
                name="saml_single_security_authority",
            ),
            models.CheckConstraint(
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
        ]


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


class RecoveryIdentity(models.Model):
    """Opaque WebAuthn user handle and the generation of the last completed recovery."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="recovery_identity",
    )
    handle = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    recovery_epoch = models.UUIDField(null=True, editable=False)
    recovered_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(recovery_epoch__isnull=True, recovered_at__isnull=True)
                           | models.Q(recovery_epoch__isnull=False, recovered_at__isnull=False)),
                name="recovery_epoch_and_timestamp",
            ),
        ]


class RecoveryPasskey(models.Model):
    """A backup-only credential, never a general login or workspace credential."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    identity = models.ForeignKey(
        RecoveryIdentity, on_delete=models.CASCADE, related_name="passkeys",
    )
    credential_id = models.BinaryField(unique=True)
    public_key = models.BinaryField()
    rp_id = models.CharField(max_length=253)
    origin = models.URLField(max_length=512)
    sign_count = models.PositiveBigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True)
    revoked_at = models.DateTimeField(null=True)


class RecoveryPasskeyChallenge(models.Model):
    """Short-lived, exact-purpose proof; not an API session or login token."""

    class Kind(models.TextChoices):
        REGISTER = "register", "Register backup passkey"
        ASSERT = "assert", "Verify backup passkey"
        REENROLL = "reenroll", "Verify replacement authenticator"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    identity = models.ForeignKey(RecoveryIdentity, on_delete=models.CASCADE)
    kind = models.CharField(max_length=12, choices=Kind.choices)
    # Either exact dashboard token ID or existing pre-MFA challenge cache key.
    token = models.ForeignKey("controlplane.ControlToken", null=True, on_delete=models.CASCADE)
    login_challenge_key = models.CharField(max_length=128, blank=True)
    mfa_confirmed_at = models.DateTimeField()
    rp_id = models.CharField(max_length=253)
    origin = models.URLField(max_length=512)
    challenge = models.BinaryField()
    pending_encrypted_secret = models.TextField(blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    passkey = models.ForeignKey(RecoveryPasskey, null=True, on_delete=models.CASCADE)
    expires_at = models.DateTimeField(db_index=True)
    consumed_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(kind="register", token__isnull=False, login_challenge_key="",
                             passkey__isnull=True)
                    | (models.Q(kind="assert", token__isnull=True, passkey__isnull=True)
                       & ~models.Q(login_challenge_key=""))
                    | (models.Q(kind="reenroll", token__isnull=True, passkey__isnull=False)
                       & ~models.Q(login_challenge_key=""))
                ),
                name="recovery_challenge_exact_purpose",
            ),
        ]


class WorkspaceSAMLDomain(models.Model):
    """One exact, expiring DNS proof per workspace; pending claims reserve nothing."""

    configuration = models.OneToOneField(WorkspaceSAMLConfiguration, on_delete=models.CASCADE)
    configuration_revision = models.UUIDField()
    domain = models.CharField(max_length=253)
    proof = models.CharField(max_length=64)
    proof_expires_at = models.DateTimeField()
    verified_at = models.DateTimeField(null=True)
    verified_until = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["domain"], condition=models.Q(verified_at__isnull=False),
                name="unique_verified_saml_domain",
            ),
            models.CheckConstraint(
                condition=(models.Q(verified_at__isnull=True, verified_until__isnull=True)
                           | models.Q(verified_at__isnull=False, verified_until__isnull=False)),
                name="saml_domain_verified_timestamp_pair",
            ),
        ]
