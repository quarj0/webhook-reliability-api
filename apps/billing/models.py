import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class WorkspaceGoAllocation(models.Model):
    """Source-side reservation; only fleet Flex capacity may grow monotonically."""

    class Source(models.TextChoices):
        FREE = "free", "Free calendar month"
        TEAM = "team", "Team prepaid period"
        FLEX = "flex", "Flex credits"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    subscription = models.ForeignKey(
        "controlplane.ProjectSubscription", on_delete=models.CASCADE, null=True,
    )
    epoch = models.PositiveBigIntegerField()
    target_id = models.UUIDField(null=True)
    month = models.DateField()
    source = models.CharField(max_length=4, choices=Source)
    period_start = models.DateTimeField(null=True)
    expires_at = models.DateTimeField()
    units = models.PositiveBigIntegerField()
    project_ids = models.JSONField()
    refund_seal_requested_at = models.DateTimeField(null=True)
    consumed = models.PositiveBigIntegerField(null=True)
    observed_consumed = models.PositiveBigIntegerField(null=True)
    usage_observed_at = models.DateTimeField(null=True)
    project_usage = models.JSONField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["workspace", "month"], name="go_escrow_month"),
            models.CheckConstraint(
                condition=(models.Q(source="free", subscription__isnull=True)
                           | models.Q(source="flex", subscription__isnull=False)
                           | models.Q(source="team", subscription__isnull=False)),
                name="go_escrow_source_subscription",
            ),
            models.UniqueConstraint(fields=["workspace", "epoch"], name="go_escrow_epoch"),
            models.CheckConstraint(
                condition=models.Q(units__gt=0, epoch__gt=0),
                name="go_escrow_positive",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(consumed__isnull=True) | models.Q(consumed__lte=models.F("units"))
                ),
                name="go_escrow_consumed",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(observed_consumed__isnull=True)
                    | models.Q(observed_consumed__lte=models.F("units"), consumed__isnull=True,
                               usage_observed_at__isnull=False)
                ),
                name="go_escrow_observed_consumed",
            ),
        ]


class UsdCheckoutQuote(models.Model):
    """Accepted terms persist alongside a GHS billing record through settlement."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey("webhooks.Project", on_delete=models.CASCADE)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    plan_code = models.CharField(max_length=8)
    bundles = models.PositiveSmallIntegerField()
    list_amount_minor = models.PositiveIntegerField()
    fx_source = models.CharField(max_length=64)
    fx_observed_at = models.DateTimeField()
    fx_ghs_per_usd = models.DecimalField(max_digits=16, decimal_places=12)
    plan = models.JSONField()
    expires_at = models.DateTimeField(db_index=True)
    record = models.OneToOneField(
        "controlplane.BillingRecord", null=True, on_delete=models.CASCADE,
    )
    integration_identity = models.CharField(max_length=64, blank=True)
    authorization_url = models.URLField(max_length=2048, blank=True)


class WorkspaceEnterpriseContract(models.Model):
    """Canonical approved commercial Enterprise agreement, never a feature rollout grant."""

    class Status(models.TextChoices):
        APPROVED = "approved", "Approved"
        REVOKED = "revoked", "Revoked"
        SUPERSEDED = "superseded", "Superseded"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    # Opaque reference to an independently approved actual commercial agreement.
    reference = models.CharField(max_length=160, unique=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.APPROVED)
    valid_from = models.DateTimeField()
    valid_until = models.DateTimeField()
    approved_at = models.DateTimeField(default=timezone.now)
    status_changed_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace"], condition=models.Q(status="approved"),
                name="one_approved_enterprise_contract",
            ),
            models.CheckConstraint(
                condition=models.Q(valid_until__gt=models.F("valid_from")),
                name="enterprise_contract_valid_window",
            ),
            models.CheckConstraint(
                condition=~models.Q(reference="") & models.Q(
                    status__in=["approved", "revoked", "superseded"],
                ),
                name="enterprise_contract_reference_status",
            ),
        ]


class CreditHoldNotificationHealth(models.Model):
    """Global notification-worker lease, not a customer feature flag."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    ready_at = models.DateTimeField()


class CreditHoldExpiryNotice(models.Model):
    """Durable, idempotent billing email outbox; never stores event payloads."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    target_id = models.UUIDField()
    bucket = models.DateTimeField()
    expired_units = models.PositiveBigIntegerField()
    expired_routed_items = models.PositiveBigIntegerField()
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    claim_token = models.UUIDField(null=True)
    sent_at = models.DateTimeField(null=True)
    abandoned_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("target_id", "workspace", "bucket"), name="unique_credit_hold_notice",
            ),
        ]
        indexes = [
            models.Index(
                fields=["next_attempt_at", "id"], name="credit_hold_notice_due_idx",
                condition=models.Q(sent_at__isnull=True, abandoned_at__isnull=True),
            ),
        ]


class MandateRehearsalPolicy(models.Model):
    """Independently approved simulation terms, not a payable price catalog."""

    PURPOSES = [("metered", "Metered"), ("recurring", "Recurring")]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    purpose = models.CharField(max_length=10, choices=PURPOSES)
    revision = models.PositiveIntegerField()
    approval_reference = models.CharField(max_length=160, editable=False)
    legal_version = models.CharField(max_length=64)
    starts_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    terms = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["purpose", "revision"], name="mandate_policy_revision"),
            models.UniqueConstraint(fields=["purpose", "starts_at"], name="mandate_policy_start"),
            models.CheckConstraint(
                condition=(
                    models.Q(purpose__in=["metered", "recurring"], revision__gt=0)
                    & models.Q(expires_at__gt=models.F("starts_at"))
                    & ~models.Q(approval_reference="")
                    & ~models.Q(legal_version="")
                ),
                name="mandate_policy_valid",
            ),
        ]


class MandateRehearsalConsent(models.Model):
    """Explicit test-only consent receipt, not reusable payment authorization."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey("webhooks.Project", on_delete=models.CASCADE)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    policy = models.ForeignKey(MandateRehearsalPolicy, on_delete=models.PROTECT)
    request_id = models.UUIDField()
    digest = models.CharField(max_length=64)
    currency = models.CharField(max_length=3)
    cap_minor = models.PositiveBigIntegerField()
    opted_in_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["project", "actor", "request_id"], name="mandate_consent_idempotency",
            ),
            models.CheckConstraint(
                condition=models.Q(cap_minor__gt=0) & (
                    models.Q(revoked_at__isnull=True)
                    | models.Q(revoked_at__gte=models.F("opted_in_at"))
                ),
                name="mandate_consent_valid",
            ),
        ]


class MandateRehearsalWindow(models.Model):
    """Workspace-scoped simulation maximum; not a billing balance or invoice."""

    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    start = models.DateField()
    currency = models.CharField(max_length=3)
    cap_minor = models.PositiveBigIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "start", "currency"], name="mandate_window_once",
            ),
        ]


class MandateRehearsalReservation(models.Model):
    """Cannot be sent to a provider or change BillingRecord or funded quota."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    consent = models.ForeignKey(MandateRehearsalConsent, on_delete=models.CASCADE)
    window = models.ForeignKey(MandateRehearsalWindow, on_delete=models.CASCADE)
    request_id = models.UUIDField()
    amount_minor = models.PositiveBigIntegerField()
    renewal_cycle_start = models.DateTimeField(null=True)
    created_at = models.DateTimeField()
    cancelled_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["window", "request_id"], name="mandate_reservation_once",
            ),
            models.CheckConstraint(
                condition=models.Q(amount_minor__gt=0) & (
                    models.Q(cancelled_at__isnull=True)
                    | models.Q(cancelled_at__gte=models.F("created_at"))
                ),
                name="mandate_reservation_valid",
            ),
        ]
