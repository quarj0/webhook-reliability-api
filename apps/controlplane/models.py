import hashlib
import hmac
import secrets
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.webhooks.models import Account, Project


def generate_control_token_material() -> tuple[str, str, str]:
    prefix = secrets.token_hex(8)
    secret = secrets.token_urlsafe(32)
    raw_token = f"whrctl_{prefix}_{secret}"
    digest = hashlib.sha256(raw_token.encode()).hexdigest()
    return raw_token, prefix, digest


class AccountMembership(models.Model):
    class Role(models.TextChoices):
        OWNER = "owner", "Owner"
        ADMIN = "admin", "Admin"
        DEVELOPER = "developer", "Developer"
        CONTRIBUTOR = "contributor", "Contributor"
        VIEWER = "viewer", "Viewer"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    account = models.ForeignKey(
        Account, on_delete=models.CASCADE, related_name="memberships"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="webhook_account_memberships",
    )
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.VIEWER)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["account__name", "user__username"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "user"],
                name="uniq_ctl_member_account_user",
            )
        ]

    def __str__(self) -> str:
        return f"{self.user} @ {self.account} ({self.role})"


class ControlToken(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="webhook_control_tokens",
    )
    name = models.CharField(max_length=120, default="Dashboard session")
    prefix = models.CharField(max_length=16, unique=True, editable=False)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    last_four = models.CharField(max_length=4, editable=False)
    is_active = models.BooleanField(default=True)
    expires_at = models.DateTimeField()
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    mfa_verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["user", "created_at"], name="ctl_token_user_created_idx"
            ),
        ]

    @classmethod
    def issue(
        cls, *, user, name: str, expires_at, mfa_verified=False
    ) -> tuple[ControlToken, str]:
        raw_token, prefix, digest = generate_control_token_material()
        token = cls.objects.create(
            user=user,
            name=name,
            prefix=prefix,
            token_hash=digest,
            last_four=raw_token[-4:],
            expires_at=expires_at,
            mfa_verified_at=timezone.now() if mfa_verified else None,
        )
        return token, raw_token

    def matches(self, raw_token: str) -> bool:
        digest = hashlib.sha256(raw_token.encode()).hexdigest()
        return hmac.compare_digest(digest, self.token_hash)

    def is_usable(self) -> bool:
        if not self.is_active or self.revoked_at is not None:
            return False
        if self.expires_at <= timezone.now():
            return False
        return self.user.is_active

    @property
    def masked_token(self) -> str:
        return f"whrctl_{self.prefix}_...{self.last_four}"

    def revoke(self) -> None:
        self.is_active = False
        self.revoked_at = timezone.now()
        self.save(update_fields=["is_active", "revoked_at"])

    def __str__(self) -> str:
        return f"{self.user} / {self.name} ({self.masked_token})"


class ProjectSubscription(models.Model):
    class Provider(models.TextChoices):
        DIRECT = "direct", "Direct"
        RAPIDAPI = "rapidapi", "RapidAPI"
        JOJAPI = "jojapi", "JoJ API"
        MANUAL = "manual", "Manual"

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        TRIALING = "trialing", "Trialing"
        PAST_DUE = "past_due", "Past due"
        CANCELLED = "cancelled", "Cancelled"
        INACTIVE = "inactive", "Inactive"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.OneToOneField(
        Project,
        on_delete=models.CASCADE,
        related_name="subscription",
    )
    provider = models.CharField(max_length=20, choices=Provider.choices)
    plan_code = models.CharField(max_length=80)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.ACTIVE
    )
    external_customer_id = models.CharField(max_length=255, blank=True)
    external_subscription_id = models.CharField(max_length=255, blank=True)
    current_period_end = models.DateTimeField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(
                fields=["provider", "plan_code"], name="ctl_sub_provider_plan_idx"
            ),
            models.Index(
                fields=["status", "updated_at"], name="ctl_sub_status_updated_idx"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.project} / {self.provider}:{self.plan_code} [{self.status}]"


class SubscriptionEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    subscription = models.ForeignKey(
        ProjectSubscription,
        on_delete=models.CASCADE,
        related_name="events",
    )
    event_type = models.CharField(max_length=120)
    payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["subscription", "created_at"],
                name="ctl_sub_event_created_idx",
            )
        ]

    def __str__(self) -> str:
        return f"{self.subscription_id} / {self.event_type}"


class ExternalConsumerIdentity(models.Model):
    class Provider(models.TextChoices):
        RAPIDAPI = "rapidapi", "RapidAPI"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    provider = models.CharField(max_length=20, choices=Provider.choices)
    external_id = models.CharField(max_length=255)
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="external_consumer_identities",
    )
    metadata = models.JSONField(default=dict, blank=True)
    last_seen_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["provider", "external_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "external_id"],
                name="uniq_ctl_ext_provider_id",
            ),
            models.UniqueConstraint(
                fields=["provider", "project"],
                name="uniq_ctl_ext_provider_proj",
            ),
        ]
        indexes = [
            models.Index(
                fields=["provider", "last_seen_at"], name="ctl_ext_provider_seen_idx"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.provider}:{self.external_id} -> {self.project}"


class EmailChallenge(models.Model):
    """One-time proof of control over an email address (never store raw code)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(max_length=150, db_index=True)
    workspace_name = models.CharField(max_length=120, blank=True)
    code_digest = models.CharField(max_length=64)
    attempts = models.PositiveSmallIntegerField(default=0)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["email", "-created_at"], name="ctl_email_chal_recent_idx"
            ),
        ]


class OAuthIdentity(models.Model):
    """Federated identity keyed by provider subject, never mutable email."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    provider = models.CharField(max_length=32, default="google")
    subject = models.CharField(max_length=255)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="webhook_oauth_identities",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "subject"], name="uniq_ctl_oauth_provider_subject"
            ),
        ]


class WorkspaceInvitation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    account = models.ForeignKey(
        "webhooks.Account", on_delete=models.CASCADE, related_name="invitations"
    )
    email = models.EmailField(max_length=150)
    role = models.CharField(max_length=20, choices=AccountMembership.Role.choices)
    token_digest = models.CharField(max_length=64, unique=True)
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="sent_webhook_invites",
    )
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["account", "email"], name="ctl_invite_account_email_idx"
            ),
        ]


class UserMFA(models.Model):
    """Encrypted TOTP seed and hashed single-use recovery codes."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="webhook_mfa"
    )
    encrypted_secret = models.TextField()
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_counter = models.BigIntegerField(default=-1)
    recovery_digests = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)


class BillingRecord(models.Model):
    """Local source of truth for charges from direct and marketplace channels."""

    class Provider(models.TextChoices):
        DIRECT = "direct", "Direct"
        RAPIDAPI = "rapidapi", "RapidAPI"
        JOJAPI = "jojapi", "JoJ API"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        ABANDONED = "abandoned", "Abandoned"
        REFUNDED = "refunded", "Refunded"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    subscription = models.ForeignKey(
        ProjectSubscription, on_delete=models.PROTECT, related_name="billing_records"
    )
    provider = models.CharField(max_length=20, choices=Provider.choices)
    external_id = models.CharField(max_length=255)
    plan_code = models.CharField(max_length=80, blank=True)
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3)
    # Snapshot of the actual Flex credits granted at verified settlement.
    # Historical charges without a snapshot must be reviewed before refunds.
    credits_granted = models.PositiveIntegerField(null=True, blank=True)
    purchase_terms = models.JSONField(null=True, blank=True, editable=False)
    status = models.CharField(max_length=20, choices=Status.choices)
    occurred_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "external_id"], name="uniq_ctl_billing_provider_ref"
            ),
        ]


class UsdCheckoutQuote(models.Model):
    """An owner-approved charge and immutable rate observation."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    plan_code = models.CharField(max_length=8)
    bundles = models.PositiveSmallIntegerField()
    list_amount_minor = models.PositiveIntegerField()
    fx_source = models.CharField(max_length=64)
    fx_observed_at = models.DateTimeField()
    fx_ghs_per_usd = models.DecimalField(max_digits=16, decimal_places=12)
    plan = models.JSONField()
    expires_at = models.DateTimeField(db_index=True)
    record = models.OneToOneField(BillingRecord, null=True, on_delete=models.CASCADE)
    integration_identity = models.CharField(max_length=64, blank=True)
    authorization_url = models.URLField(max_length=2048, blank=True)


class BillingRefund(models.Model):
    """Paystack-confirmed refund state, isolated through its original project charge."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        NEEDS_ATTENTION = "needs-attention", "Needs attention"
        FAILED = "failed", "Failed"
        PROCESSED = "processed", "Processed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    billing_record = models.ForeignKey(
        BillingRecord, on_delete=models.PROTECT, related_name="refunds"
    )
    provider_refund_id = models.CharField(max_length=64, unique=True)
    refund_reference = models.CharField(max_length=100, blank=True)
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=20, choices=Status.choices)
    entitlement_adjusted = models.BooleanField(default=False)
    reconciled = models.BooleanField(default=False)
    requires_review = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(
                fields=["billing_record", "-updated_at"], name="ctl_refund_charge_recent"
            ),
        ]


class WorkspaceAuditEvent(models.Model):
    """Security-sensitive workspace actions, without credentials or tokens."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    account = models.ForeignKey(
        "webhooks.Account", on_delete=models.PROTECT, related_name="security_events"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="webhook_security_events",
    )
    action = models.CharField(max_length=80)
    subject = models.CharField(max_length=255, blank=True)
    metadata = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["account", "-created_at"],
                name="ctl_workspace_audit_recent",
            ),
        ]
