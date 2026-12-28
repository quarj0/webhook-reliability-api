import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class WorkspaceGoAllocation(models.Model):
    """Source-side reservation; Free upgrades preserve cumulative target usage."""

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
    # Calendar counters remain cumulative across an in-month Free to Team upgrade.
    free_consumed = models.PositiveBigIntegerField(default=0, db_default=0)
    pending_free_units = models.PositiveBigIntegerField(null=True)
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
    retention_days = models.PositiveSmallIntegerField(null=True, blank=True)
    valid_until = models.DateTimeField()
    approved_at = models.DateTimeField(default=timezone.now)
    status_changed_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(retention_days__range=(7, 360)),
                name="contract_retention_range",
            ),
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


class BillingCheckoutIntent(models.Model):
    """Owner-scoped request receipt linked to, not replacing, the charge ledger."""

    class State(models.TextChoices):
        INITIALIZING = "initializing", "Initializing payment link"
        READY = "ready", "Payment link ready"
        UNCONFIRMED = "unconfirmed", "Provider initialization not confirmed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    subscription = models.ForeignKey(
        "controlplane.ProjectSubscription", on_delete=models.CASCADE,
    )
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    charge = models.OneToOneField("controlplane.BillingRecord", on_delete=models.CASCADE)
    key_digest = models.CharField(max_length=64, editable=False)
    request_digest = models.CharField(max_length=64, editable=False)
    integration_identity = models.CharField(max_length=64, editable=False)
    state = models.CharField(max_length=12, choices=State, default=State.INITIALIZING)
    authorization_url = models.URLField(max_length=2048, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["subscription", "owner", "key_digest"], name="billing_intent_idempotency",
            ),
            models.CheckConstraint(
                condition=(
                    (models.Q(state="ready") & ~models.Q(authorization_url=""))
                    | models.Q(state__in=["initializing", "unconfirmed"], authorization_url="")
                ),
                name="billing_intent_link_only_ready",
            ),
        ]


class CommercialOfferVersion(models.Model):
    """An independently approved fixed one-time offer; never updated after insert."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plan_code = models.CharField(max_length=8, choices=[("flex", "Flex"), ("team", "Team")])
    revision = models.PositiveIntegerField()
    approval_reference = models.CharField(max_length=160, editable=False)
    approved_at = models.DateTimeField()
    effective_from = models.DateTimeField()
    effective_until = models.DateTimeField()
    consent_version = models.CharField(max_length=64)
    offer_terms = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["plan_code", "revision"], name="unique_commercial_offer_revision",
            ),
            models.UniqueConstraint(
                fields=["plan_code", "effective_from"], name="unique_commercial_offer_start",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(plan_code__in=["flex", "team"], revision__gt=0)
                    & ~models.Q(approval_reference="")
                    & ~models.Q(consent_version="")
                    & models.Q(approved_at__lte=models.F("effective_from"))
                    & models.Q(effective_from__lt=models.F("effective_until"))
                ),
                name="commercial_offer_approval_window",
            ),
        ]


class CommercialQuoteConsent(models.Model):
    """Owner confirmation only; a reserved BillingRecord is the sole charge authority."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    offer = models.ForeignKey(CommercialOfferVersion, on_delete=models.PROTECT)
    project = models.ForeignKey("webhooks.Project", on_delete=models.CASCADE)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    terms_digest = models.CharField(max_length=64)
    issued_at = models.DateTimeField()
    expires_at = models.DateTimeField(db_index=True)
    consented_at = models.DateTimeField(null=True)
    revoked_at = models.DateTimeField(null=True)
    authorized_at = models.DateTimeField(null=True)
    provider_identity = models.CharField(max_length=64, blank=True)
    record = models.OneToOneField("controlplane.BillingRecord", null=True, on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(issued_at__lt=models.F("expires_at")),
                name="commercial_quote_expiry_window",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(record__isnull=True, authorized_at__isnull=True, provider_identity="")
                    | models.Q(
                        record__isnull=False,
                        authorized_at__isnull=False,
                        consented_at__isnull=False,
                        authorized_at__gte=models.F("consented_at"),
                        authorized_at__lt=models.F("expires_at"),
                        revoked_at__isnull=True,
                    ) & ~models.Q(provider_identity="")
                ),
                name="commercial_charge_requires_consent",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(consented_at__isnull=True)
                    | models.Q(
                        consented_at__gte=models.F("issued_at"),
                        consented_at__lt=models.F("expires_at"),
                    )
                ),
                name="commercial_consent_before_expiry",
            ),
        ]

class VersionedPaymentSandboxEvidence(models.Model):
    """Immutable verified test-mode provider receipt; not a charge or activation."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    catalog_revision = models.CharField(max_length=64)
    runtime_manifest_digest = models.CharField(max_length=64)
    integration_identity = models.CharField(max_length=64)
    reference_digest = models.CharField(max_length=64, unique=True)
    transaction_digest = models.CharField(max_length=64, unique=True)
    amount_minor = models.PositiveIntegerField()
    currency = models.CharField(max_length=3)
    provider_domain = models.CharField(max_length=4)
    provider_paid_at = models.DateTimeField()
    verified_at = models.DateTimeField()
    verification_digest = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount_minor__gte=100,currency="GHS",provider_domain="test")
                & models.Q(provider_paid_at__lte=models.F("verified_at")),
                name="versioned_payment_sandbox_evidence_exact",
            ),
        ]


class CustomCheckoutPolicy(models.Model):
    """Deployment-wide commercial approval; never an editable customer offer."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    revision = models.PositiveIntegerField(unique=True)
    approval_reference = models.CharField(max_length=160)
    approved_at = models.DateTimeField()
    effective_from = models.DateTimeField(unique=True)
    effective_until = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True)
    catalog_revision = models.CharField(max_length=64)
    terms_version = models.CharField(max_length=64)
    settlement_currency = models.CharField(max_length=3)
    fx_source = models.CharField(max_length=64)
    tax_mode = models.CharField(max_length=32)
    integration_identity = models.CharField(max_length=64)
    runtime_manifest_digest = models.CharField(max_length=64)
    gateway_domain = models.CharField(max_length=4, blank=True, default="")
    sandbox_evidence = models.ForeignKey(
        VersionedPaymentSandboxEvidence, null=True, on_delete=models.PROTECT,
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(revision__gt=0, settlement_currency="GHS",
                             tax_mode="included_as_quoted")
                    & models.Q(approved_at__lte=models.F("effective_from"))
                    & models.Q(effective_from__lt=models.F("effective_until"))
                    & ~models.Q(approval_reference="")
                    & ~models.Q(terms_version="")
                ),
                name="custom_policy_approval_window",
            ),
        ]


class CustomCheckoutQuote(models.Model):
    """Immutable exact USD configuration and approved GHS settlement amount."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    project = models.ForeignKey("webhooks.Project", on_delete=models.CASCADE)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    policy = models.ForeignKey(CustomCheckoutPolicy, on_delete=models.PROTECT)
    preview_digest = models.CharField(max_length=64, unique=True)
    owner_identity = models.CharField(max_length=128, editable=False)
    selection = models.JSONField()
    amount_usd_cents = models.PositiveIntegerField()
    amount_minor = models.PositiveIntegerField()
    currency = models.CharField(max_length=3)
    fx_ghs_per_usd = models.DecimalField(max_digits=16, decimal_places=12)
    fx_observed_at = models.DateTimeField()
    terms_digest = models.CharField(max_length=64)
    issued_at = models.DateTimeField()
    expires_at = models.DateTimeField(db_index=True)
    intent = models.OneToOneField(BillingCheckoutIntent, null=True, on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(amount_usd_cents__gte=10000, amount_minor__gte=100, currency="GHS")
                    & models.Q(fx_ghs_per_usd__gt=0)
                    & models.Q(fx_observed_at__lte=models.F("issued_at"))
                    & models.Q(issued_at__lt=models.F("expires_at"))
                ),
                name="custom_quote_exact_bounds",
            ),
        ]


class CustomWorkspacePeriod(models.Model):
    """Verified purchase; the 30-day capacity clock starts only at activation."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    quote = models.OneToOneField(CustomCheckoutQuote, on_delete=models.CASCADE)
    record = models.OneToOneField("controlplane.BillingRecord", on_delete=models.CASCADE)
    contract = models.OneToOneField(
        WorkspaceEnterpriseContract, on_delete=models.CASCADE, null=True,
    )
    starts_at = models.DateTimeField(null=True)
    ends_at = models.DateTimeField(null=True)
    activation_digest = models.CharField(max_length=64, blank=True)
    activation_deadline = models.DateTimeField()
    activation_review_at = models.DateTimeField(null=True)
    credit_units = models.PositiveBigIntegerField()
    project_limit = models.PositiveSmallIntegerField()
    retention_days = models.PositiveSmallIntegerField()
    delivery_capacity_per_second = models.PositiveSmallIntegerField()
    payload_policy = models.CharField(max_length=32)
    provider_paid_at = models.DateTimeField()
    verified_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(credit_units__gte=1000000, credit_units__lte=10000000,
                             project_limit__gte=10, project_limit__lte=50,
                             retention_days__gte=7, retention_days__lte=360,
                             delivery_capacity_per_second__gte=50,
                             delivery_capacity_per_second__lte=200,
                             payload_policy="payload-64kib-v1")
                    & models.Q(provider_paid_at__lte=models.F("verified_at"))
                    & models.Q(verified_at__lt=models.F("activation_deadline"))
                    & (
                        models.Q(contract__isnull=True, starts_at__isnull=True,
                                 ends_at__isnull=True, activation_digest="")
                        | (
                            models.Q(contract__isnull=False, starts_at__isnull=False,
                                     ends_at__isnull=False,
                                     starts_at__gte=models.F("verified_at"),
                                     starts_at__lte=models.F("activation_deadline"),
                                     starts_at__lt=models.F("ends_at"))
                            & ~models.Q(activation_digest="")
                        )
                    )
                ),
                name="custom_period_exact_bounds",
            ),
            models.UniqueConstraint(
                fields=["workspace"],
                condition=models.Q(starts_at__isnull=True, revoked_at__isnull=True),
                name="one_pending_custom_period",
            ),
        ]


class EventPlanCheckoutPolicy(models.Model):
    """Deployment-wide commercial approval; never an editable customer offer."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plan_code = models.CharField(max_length=4, choices=[("flex", "Flex"), ("team", "Team")])
    revision = models.PositiveIntegerField()
    approval_reference = models.CharField(max_length=160)
    approved_at = models.DateTimeField()
    effective_from = models.DateTimeField()
    effective_until = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True)
    catalog_revision = models.CharField(max_length=64)
    terms_version = models.CharField(max_length=64)
    settlement_currency = models.CharField(max_length=3)
    fx_source = models.CharField(max_length=64)
    tax_mode = models.CharField(max_length=32)
    integration_identity = models.CharField(max_length=64)
    runtime_manifest_digest = models.CharField(max_length=64)
    gateway_domain = models.CharField(max_length=4, blank=True, default="")
    sandbox_evidence = models.ForeignKey(
        VersionedPaymentSandboxEvidence, null=True, on_delete=models.PROTECT,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["plan_code", "revision"], name="unique_event_plan_policy_revision",
            ),
            models.UniqueConstraint(
                fields=["plan_code", "effective_from"], name="unique_event_plan_policy_start",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(plan_code__in=["flex", "team"], revision__gt=0,
                             settlement_currency="GHS", tax_mode="included_as_quoted")
                    & models.Q(approved_at__lte=models.F("effective_from"))
                    & models.Q(effective_from__lt=models.F("effective_until"))
                    & ~models.Q(approval_reference="")
                    & ~models.Q(terms_version="")
                ),
                name="event_plan_policy_window",
            ),
        ]


class EventPlanCheckoutQuote(models.Model):
    """Immutable exact USD configuration and approved GHS settlement amount."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    project = models.ForeignKey("webhooks.Project", on_delete=models.CASCADE)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    policy = models.ForeignKey(EventPlanCheckoutPolicy, on_delete=models.PROTECT)
    preview_digest = models.CharField(max_length=64, unique=True)
    owner_identity = models.CharField(max_length=128, editable=False)
    selection = models.JSONField()
    amount_usd_cents = models.PositiveIntegerField()
    amount_minor = models.PositiveIntegerField()
    currency = models.CharField(max_length=3)
    fx_ghs_per_usd = models.DecimalField(max_digits=16, decimal_places=12)
    fx_observed_at = models.DateTimeField()
    terms_digest = models.CharField(max_length=64)
    issued_at = models.DateTimeField()
    expires_at = models.DateTimeField(db_index=True)
    intent = models.OneToOneField(BillingCheckoutIntent, null=True, on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(amount_usd_cents__gte=500, amount_minor__gte=100, currency="GHS")
                    & models.Q(fx_ghs_per_usd__gt=0)
                    & models.Q(fx_observed_at__lte=models.F("issued_at"))
                    & models.Q(issued_at__lt=models.F("expires_at"))
                ),
                name="event_plan_quote_bounds",
            ),
        ]


class EventPlanPurchase(models.Model):
    """Verified funding, separate from event-v1 grants; activation is independent."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    quote = models.OneToOneField(EventPlanCheckoutQuote, on_delete=models.CASCADE)
    record = models.OneToOneField("controlplane.BillingRecord", on_delete=models.CASCADE)
    plan_code = models.CharField(max_length=4, choices=[("flex", "Flex"), ("team", "Team")])
    credit_units = models.PositiveBigIntegerField()
    project_limit = models.PositiveSmallIntegerField()
    retention_days = models.PositiveSmallIntegerField()
    payload_policy = models.CharField(max_length=32)
    provider_paid_at = models.DateTimeField()
    verified_at = models.DateTimeField()
    activation_deadline = models.DateTimeField()
    activated_at = models.DateTimeField(null=True)
    period_starts_at = models.DateTimeField(null=True)
    period_ends_at = models.DateTimeField(null=True)
    activation_digest = models.CharField(max_length=64, blank=True)
    activation_review_at = models.DateTimeField(null=True)
    revoked_at = models.DateTimeField(null=True)
    seal_requested_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    (
                        models.Q(plan_code="flex",
                                 credit_units__in=[25000, 100000, 250000, 1000000],
                                 project_limit=3, retention_days=30)
                        | models.Q(plan_code="team", credit_units__gte=250000,
                                   credit_units__lte=10000000, project_limit=10, retention_days=90)
                    )
                    & models.Q(payload_policy="payload-64kib-v1")
                    & models.Q(provider_paid_at__lte=models.F("verified_at"))
                    & models.Q(verified_at__lt=models.F("activation_deadline"))
                    & (
                        models.Q(revoked_at__isnull=True)
                        | models.Q(seal_requested_at__isnull=False,
                                   seal_requested_at__lte=models.F("revoked_at"))
                    )
                    & (
                        models.Q(activated_at__isnull=True, period_starts_at__isnull=True,
                                 period_ends_at__isnull=True, activation_digest="")
                        | (
                            models.Q(activated_at__isnull=False,
                                     activated_at__gte=models.F("verified_at"),
                                     activated_at__lte=models.F("activation_deadline"))
                            & ~models.Q(activation_digest="")
                            & (
                                models.Q(plan_code="flex", period_starts_at__isnull=True,
                                         period_ends_at__isnull=True)
                                | models.Q(plan_code="team",
                                           period_starts_at=models.F("activated_at"),
                                           period_starts_at__isnull=False,
                                           period_ends_at__isnull=False,
                                           period_ends_at__gt=models.F("period_starts_at"))
                            )
                        )
                    )
                ),
                name="event_plan_purchase_bounds",
            ),
            models.UniqueConstraint(
                fields=["workspace"],
                condition=models.Q(activated_at__isnull=True, revoked_at__isnull=True),
                name="one_pending_event_plan_purchase",
            ),
        ]


class EventPlanLegacyReservation(models.Model):
    """Exact old event-v1 residual transferred once with same-DB target authority."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    subscription = models.OneToOneField(
        "controlplane.ProjectSubscription", on_delete=models.PROTECT,
    )
    transition_purchase = models.ForeignKey(EventPlanPurchase, on_delete=models.PROTECT)
    legacy_allocation = models.OneToOneField(
        WorkspaceGoAllocation, null=True, on_delete=models.PROTECT,
    )
    target_id = models.UUIDField()
    units = models.PositiveBigIntegerField()
    balance_before = models.PositiveBigIntegerField()
    balance_after = models.PositiveBigIntegerField()
    legacy_allocated = models.PositiveBigIntegerField(null=True)
    legacy_consumed = models.PositiveBigIntegerField(null=True)
    terms_sha256 = models.CharField(max_length=64, blank=True, editable=False)
    reservation_digest = models.CharField(max_length=64, blank=True, editable=False)
    reserved_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True)
    reconciled_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(units__gt=0, balance_before=models.F("units"), balance_after=0)
                    & (
                        models.Q(legacy_allocation__isnull=True, legacy_allocated__isnull=True,
                                 legacy_consumed__isnull=True)
                        | models.Q(legacy_allocation__isnull=False, legacy_allocated__isnull=False,
                                   legacy_consumed__isnull=False,
                                   legacy_consumed__lte=models.F("legacy_allocated"))
                    )
                ),
                name="event_plan_legacy_exact_balance",
            ),
        ]


class CustomGoPeriodAllocation(models.Model):
    """Separate, immutable source reservation for a verified Custom purchase."""

    period = models.OneToOneField(
        CustomWorkspacePeriod, primary_key=True, on_delete=models.CASCADE
    )
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    target_id = models.UUIDField()
    terms_digest = models.CharField(max_length=64)
    runtime_manifest_digest = models.CharField(max_length=64)
    project_ids = models.JSONField()
    units = models.PositiveBigIntegerField()
    reserved_at = models.DateTimeField(default=timezone.now)
    prepared_at = models.DateTimeField(null=True)
    preparation_expires_at = models.DateTimeField(null=True)
    preparation_digest = models.CharField(max_length=64, blank=True)
    activation_confirmed_at = models.DateTimeField(null=True)
    activation_digest = models.CharField(max_length=64, blank=True)
    seal_requested_at = models.DateTimeField(null=True)
    sealed_at = models.DateTimeField(null=True)
    consumed = models.PositiveBigIntegerField(null=True)
    project_usage = models.JSONField(null=True)
    reconciled_at = models.DateTimeField(null=True)
    cancelled_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace"],
                condition=models.Q(
                    reconciled_at__isnull=True, cancelled_at__isnull=True
                ),
                name="one_unsettled_custom_escrow",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(cancelled_at__isnull=True)
                    | models.Q(
                        activation_confirmed_at__isnull=True,
                        reconciled_at__isnull=True,
                        seal_requested_at__isnull=False,
                    )
                ),
                name="custom_pending_cancellation_only",
            ),
            models.CheckConstraint(
                condition=models.Q(units__gte=1000000, units__lte=10000000),
                name="custom_escrow_units_range",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        prepared_at__isnull=True,
                        preparation_expires_at__isnull=True,
                        preparation_digest="",
                        activation_confirmed_at__isnull=True,
                        activation_digest="",
                    )
                    | models.Q(
                        prepared_at__isnull=False,
                        preparation_expires_at__isnull=False,
                        preparation_expires_at__gt=models.F("prepared_at"),
                        preparation_digest__regex=r"^[a-f0-9]{64}$",
                        activation_confirmed_at__isnull=False,
                        activation_digest__regex=r"^[a-f0-9]{64}$",
                    )
                ),
                name="custom_escrow_activation",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        reconciled_at__isnull=True,
                        sealed_at__isnull=True,
                        consumed__isnull=True,
                        project_usage__isnull=True,
                    )
                    | models.Q(
                        reconciled_at__isnull=False,
                        sealed_at__isnull=False,
                        seal_requested_at__isnull=False,
                        consumed__isnull=False,
                        consumed__lte=models.F("units"),
                        project_usage__isnull=False,
                    )
                ),
                name="custom_escrow_reconciliation",
            ),
        ]


class CustomPendingCancellation(models.Model):
    """Verified full refund before any Custom target activation; not a zero-unit settlement."""

    period = models.OneToOneField(
        CustomWorkspacePeriod, primary_key=True, on_delete=models.PROTECT
    )
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.PROTECT)
    refund = models.OneToOneField(
        "controlplane.BillingRefund", on_delete=models.PROTECT
    )
    target_id = models.UUIDField()
    terms_digest = models.CharField(max_length=64)
    runtime_manifest_digest = models.CharField(max_length=64)
    cancelled_at = models.DateTimeField()


class EventPlanFreePeriod(models.Model):
    """Versioned Free calendar authority; unique per workspace and UTC month."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.PROTECT)
    calendar_month = models.DateField()
    period_starts_at = models.DateTimeField()
    period_ends_at = models.DateTimeField()
    activated_at = models.DateTimeField()
    activation_project_id = models.UUIDField()
    target_id = models.UUIDField()
    runtime_manifest_digest = models.CharField(max_length=64)
    terms_sha256 = models.CharField(max_length=64)
    source_digest = models.CharField(max_length=64)
    units = models.PositiveBigIntegerField(default=50000)
    retention_days = models.PositiveSmallIntegerField(default=7)
    project_limit = models.PositiveSmallIntegerField(default=1)
    payload_policy = models.CharField(max_length=32, default="payload-64kib-v1")
    sealed_at = models.DateTimeField(null=True)
    consumed = models.PositiveBigIntegerField(null=True)
    seal_reason = models.CharField(max_length=16, blank=True)
    transition_purchase = models.OneToOneField(
        EventPlanPurchase, null=True, on_delete=models.PROTECT,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace","calendar_month"],name="one_event_plan_free_month",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(units=50000,retention_days=7,project_limit=1,
                             payload_policy="payload-64kib-v1")
                    & models.Q(period_starts_at__lte=models.F("activated_at"),
                               activated_at__lt=models.F("period_ends_at"))
                    & models.Q(runtime_manifest_digest__regex=r"^[a-f0-9]{64}$",
                               terms_sha256__regex=r"^[a-f0-9]{64}$",
                               source_digest__regex=r"^[a-f0-9]{64}$")
                    & (
                        models.Q(sealed_at__isnull=True, consumed__isnull=True, seal_reason="",
                                 transition_purchase__isnull=True)
                        | (
                            models.Q(sealed_at__isnull=False, consumed__isnull=False,
                                     consumed__lte=50000, sealed_at__gte=models.F("activated_at"))
                            & (
                                models.Q(seal_reason="expired", transition_purchase__isnull=True)
                                | models.Q(seal_reason="paid_transition",
                                           transition_purchase__isnull=False)
                                | models.Q(seal_reason="custom_transfer",
                                           transition_purchase__isnull=True)
                            )
                        )
                    )
                ),
                name="event_plan_free_calendar_bounds",
            ),
        ]


class EventPlanLotReconciliation(models.Model):
    """Immutable exact source witness for a terminal versioned target lot."""

    lot_id = models.UUIDField(primary_key=True, editable=False)
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.PROTECT)
    target_id = models.UUIDField()
    purchase = models.OneToOneField(EventPlanPurchase, null=True, on_delete=models.PROTECT)
    legacy_reservation = models.OneToOneField(
        EventPlanLegacyReservation, null=True, on_delete=models.PROTECT,
    )
    policy = models.CharField(max_length=32)
    reason = models.CharField(
        max_length=12,
        choices=[("consumed", "Consumed"), ("expired", "Expired"), ("revoked", "Revoked")],
    )
    allocated = models.PositiveBigIntegerField()
    consumed = models.PositiveBigIntegerField()
    project_usage = models.JSONField()
    sealed_at = models.DateTimeField()
    reconciled_at = models.DateTimeField()
    evidence_sha256 = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    (models.Q(purchase__isnull=False, legacy_reservation__isnull=True,
                              policy="payload-64kib-v1")
                     | models.Q(purchase__isnull=True, legacy_reservation__isnull=False,
                                policy="event-v1"))
                    & models.Q(allocated__gt=0, consumed__lte=models.F("allocated"))
                    & models.Q(sealed_at__lte=models.F("reconciled_at"))
                    & models.Q(reason__in=["consumed", "expired", "revoked"])
                    & models.Q(evidence_sha256__regex=r"^[a-f0-9]{64}$")
                ),
                name="event_plan_lot_exact_settlement",
            ),
        ]



class EventPlanFreeCustomTransition(models.Model):
    """Same-transaction exact source Free seal to verified activated Custom period."""

    free_period = models.OneToOneField(
        EventPlanFreePeriod,primary_key=True,on_delete=models.PROTECT,
    )
    custom_period = models.OneToOneField(CustomWorkspacePeriod,on_delete=models.PROTECT)
    target_id = models.UUIDField()
    sealed_at = models.DateTimeField()
    consumed = models.PositiveBigIntegerField()
    transaction_id = models.CharField(max_length=32,editable=False,blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(consumed__lte=50000,transaction_id__regex=r"^[0-9]+$"),
                name="free_custom_transition_exact_bounds",
            ),
        ]

class VersionedCreditHoldExpiryNotice(models.Model):
    """Typed expiry metadata; never counts uncharged notifications as credits."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    target_id = models.UUIDField()
    bucket = models.DateTimeField()
    batch_digest = models.CharField(max_length=64)
    receipt_count = models.PositiveSmallIntegerField()
    recipient_digest = models.CharField(max_length=64, blank=True)
    expired_outbound_events = models.PositiveBigIntegerField()
    expired_inbound_notifications = models.PositiveBigIntegerField()
    expired_routed_items = models.PositiveBigIntegerField()
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    claim_token = models.UUIDField(null=True)
    sent_at = models.DateTimeField(null=True)
    abandoned_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("target_id", "workspace", "batch_digest"),
                name="unique_versioned_hold_notice",
            ),
            models.CheckConstraint(
                condition=(
                    (models.Q(expired_outbound_events__gt=0)
                     | models.Q(expired_inbound_notifications__gt=0))
                    & models.Q(expired_routed_items__gte=models.F("expired_outbound_events"))
                    & models.Q(receipt_count__gte=1, receipt_count__lte=250)
                    & models.Q(batch_digest__regex=r"^[a-f0-9]{64}$")
                    & (models.Q(recipient_digest="")
                       | models.Q(recipient_digest__regex=r"^[a-f0-9]{64}$"))
                ),
                name="versioned_hold_notice_counts",
            ),
        ]
        indexes = [
            models.Index(
                fields=["next_attempt_at", "id"], name="versioned_hold_notice_due",
                condition=models.Q(sent_at__isnull=True, abandoned_at__isnull=True),
            ),
        ]


class VersionedHoldNoticeHealth(models.Model):
    """Same-DB notice worker liveness, not evidence of email delivery."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    target_id = models.UUIDField()
    runtime_manifest_digest = models.CharField(max_length=64)
    ready_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(id=1, runtime_manifest_digest__regex=r"^[a-f0-9]{64}$"),
                name="versioned_hold_notice_health_exact",
            ),
        ]


class PortalDomainTerm(models.Model):
    """A separately invoiced annual domain term. Effective only on active Flex."""
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.PROTECT)
    invoice_reference = models.CharField(max_length=160, unique=True)
    valid_from = models.DateTimeField()
    valid_until = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True)
