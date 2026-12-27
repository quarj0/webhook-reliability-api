import hashlib
import hmac
import secrets
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.webhooks.models import Account, Project

CLI_DEVICE_TOKEN_NAME = "CLI browser session"
CLI_DEVICE_TOKEN_PURPOSE = "cli_device"


def generate_control_token_material() -> tuple[str, str, str]:
    prefix = secrets.token_hex(8)
    secret = secrets.token_urlsafe(32)
    raw_token = f"whrctl_{prefix}_{secret}"
    digest = hashlib.sha256(raw_token.encode()).hexdigest()
    return raw_token, prefix, digest


class UserPublicIdentity(models.Model):
    """An opaque, account-wide customer identifier distinct from the login PK."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.DB_CASCADE,
        primary_key=True, related_name="public_identity",
    )
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    @classmethod
    def for_user(cls, user):
        # The uniqueness of the OneToOneField serializes concurrent first reads.
        # New accounts and rows created during the backfill get the same stable ID.
        row, _ = cls.objects.get_or_create(user=user)
        return row.public_id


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
    class LoginMethod(models.TextChoices):
        EMAIL_CODE = "email_code", "Email code"
        GOOGLE = "google", "Google"
        PASSWORD = "password", "Password"
        SAML = "saml", "SAML SSO"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="webhook_control_tokens",
    )
    name = models.CharField(max_length=120, default="Dashboard session")
    purpose = models.CharField(
        max_length=20, blank=True, default="", db_default="", editable=False,
    )
    prefix = models.CharField(max_length=16, unique=True, editable=False)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    last_four = models.CharField(max_length=4, editable=False)
    is_active = models.BooleanField(default=True)
    expires_at = models.DateTimeField()
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    mfa_verified_at = models.DateTimeField(null=True, blank=True)
    dashboard_without_mfa = models.BooleanField(default=False, db_default=False)
    login_ip = models.GenericIPAddressField(null=True, blank=True, editable=False)
    login_method = models.CharField(
        choices=LoginMethod.choices, max_length=12, null=True, editable=False,
    )
    login_device = models.CharField(max_length=64, null=True, blank=True, editable=False)
    login_metadata_source = models.CharField(max_length=20, null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["user", "created_at"], name="ctl_token_user_created_idx"
            ),
            models.Index(
                fields=["expires_at"], name="ctl_session_metadata_exp_idx",
                condition=models.Q(login_metadata_source__isnull=False),
            ),
        ]

    @classmethod
    def issue(
        cls, *, user, name: str, expires_at, mfa_verified=False, dashboard_without_mfa=False,
        login_ip=None, login_device=None, login_metadata_source=None, login_method=None,
        purpose="",
    ) -> tuple[ControlToken, str]:
        if purpose not in ("", CLI_DEVICE_TOKEN_PURPOSE):
            raise ValueError("Unsupported control credential purpose.")
        if purpose and (name != CLI_DEVICE_TOKEN_NAME or not mfa_verified or dashboard_without_mfa):
            raise ValueError("Device credential requires explicit verified issuance.")
        raw_token, prefix, digest = generate_control_token_material()
        token = cls.objects.create(
            user=user,
            name=name,
            purpose=purpose,
            prefix=prefix,
            token_hash=digest,
            last_four=raw_token[-4:],
            expires_at=expires_at,
            mfa_verified_at=timezone.now() if mfa_verified else None,
            dashboard_without_mfa=dashboard_without_mfa,
            login_method=(
                login_method if not purpose and name == "Dashboard session" and login_method in (
                    cls.LoginMethod.EMAIL_CODE, cls.LoginMethod.GOOGLE, cls.LoginMethod.PASSWORD,
                ) else None
            ),
            login_ip=login_ip if name == "Dashboard session" else None,
            login_device=login_device if name == "Dashboard session" else None,
            login_metadata_source=login_metadata_source if name == "Dashboard session" else None,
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
        self.login_ip = self.login_device = self.login_metadata_source = None
        self.save(update_fields=[
            "is_active", "revoked_at", "login_ip", "login_device", "login_metadata_source",
        ])

    def __str__(self) -> str:
        return f"{self.user} / {self.name} ({self.masked_token})"


class CLIDeviceGrant(models.Model):
    """Short-lived device challenge; a consumed grant confines its CLI token."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    device_digest = models.CharField(max_length=64, unique=True, editable=False)
    user_code_digest = models.CharField(max_length=64, unique=True, editable=False)
    expires_at = models.DateTimeField(db_index=True)
    next_poll_at = models.DateTimeField()
    interval_seconds = models.PositiveSmallIntegerField(default=5)
    inspected_session = models.ForeignKey(
        ControlToken,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="cli_device_inspections",
    )
    membership = models.ForeignKey(
        AccountMembership,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="cli_device_grants",
    )
    workspace_id = models.UUIDField(null=True, blank=True, editable=False)
    inspected_memberships = models.JSONField(default=dict, blank=True, editable=False)
    approved_role = models.CharField(max_length=20, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    denied_at = models.DateTimeField(null=True, blank=True)
    consumed_at = models.DateTimeField(null=True, blank=True)
    token = models.OneToOneField(
        ControlToken,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="cli_device_grant",
    )
    created_at = models.DateTimeField(auto_now_add=True)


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


class ProjectSubscriptionSecurityEpoch(models.Model):
    """Database-maintained generation of uninterrupted paid security authority.

    Not a feature grant: live eligibility still requires the canonical subscription
    and exact active workspace/project. No application billing writes this table.
    """

    subscription = models.OneToOneField(
        ProjectSubscription, on_delete=models.CASCADE,
        primary_key=True, related_name="security_authority",
    )
    epoch = models.UUIDField(default=uuid.uuid4, editable=False)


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
    enrollment_deferred = models.BooleanField(default=False, db_default=False)
    last_counter = models.BigIntegerField(default=-1)
    recovery_digests = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)


class BillingRecord(models.Model):
    """Local source of truth for direct and historical marketplace charges."""

    class Provider(models.TextChoices):
        DIRECT = "direct", "Direct"
        RAPIDAPI = "rapidapi", "RapidAPI"
        JOJAPI = "jojapi", "JoJ API"

    class Status(models.TextChoices):
        UNVERIFIED = "unverified", "Awaiting provider verification"
        PENDING = "pending", "Paystack pending"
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
    # Unmarked historical checkout records retain their original calendar-month terms.
    team_allowance_window = models.CharField(
        max_length=20, default="calendar_month", db_default="calendar_month",
    )
    provider_status = models.CharField(max_length=20, blank=True, default="", db_default="")
    next_verification_at = models.DateTimeField(null=True, blank=True, db_index=True)
    # Internal keyed integration identity; never exposed to customers.
    unissued_checkout_identity = models.CharField(
        max_length=64, blank=True, default="", db_default="",
    )
    checkout_absent_at = models.DateTimeField(null=True, blank=True)
    # Snapshot of the actual Flex credits granted at verified settlement.
    # Historical charges without a snapshot must be reviewed before refunds.
    credits_granted = models.PositiveIntegerField(null=True, blank=True)
    # Immutable trusted plan terms for newly reserved purchases; legacy rows are null.
    reserved_plan = models.JSONField(null=True, blank=True)
    purchase_terms = models.JSONField(null=True, blank=True, editable=False)
    status = models.CharField(max_length=20, choices=Status.choices)
    occurred_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def customer_status(self):
        # Historical abandoned records were set only from verified Paystack responses.
        if self.status in (self.Status.SUCCEEDED, self.Status.REFUNDED, self.Status.ABANDONED):
            return self.status
        if self.provider_status in ("failed", "abandoned"):
            return self.provider_status
        if self.provider_status in ("pending", "ongoing", "processing", "queued"):
            return "pending"
        if self.provider_status == "success":
            return "review_required"
        return "unverified"

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "external_id"], name="uniq_ctl_billing_provider_ref"
            ),
        ]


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


class AccountErasure(models.Model):
    """Browser approval followed by a resumable account purge."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="erasure",
    )
    session = models.ForeignKey(ControlToken, null=True, on_delete=models.SET_NULL)
    token_digest = models.CharField(max_length=64, blank=True)
    browser_digest = models.CharField(max_length=64, blank=True)
    expires_at = models.DateTimeField()
    confirmed_at = models.DateTimeField(null=True)
    purge_after = models.DateTimeField(null=True)
    workspace_ids = models.JSONField(default=list)
    project_ids = models.JSONField(default=list)


class RetainedFinancialRecord(models.Model):
    """Restricted, expiring financial facts detached from deleted identities."""

    payment_id = models.UUIDField(unique=True)
    details = models.JSONField()
    expires_at = models.DateTimeField(db_index=True)


class AccountEmailChange(models.Model):
    """Pending email change bound to the initiating dashboard session."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="email_change"
    )
    session = models.ForeignKey(ControlToken, null=True, on_delete=models.SET_NULL)
    new_email = models.EmailField(max_length=254)
    code_digest = models.CharField(max_length=64)
    attempts = models.PositiveSmallIntegerField(default=0)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
