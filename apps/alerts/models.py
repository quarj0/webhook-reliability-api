import uuid

from django.conf import settings
from django.db import models
from django.db.models.functions import Now
from django.utils import timezone

from apps.webhooks.models import Account, DeliveryAttempt, Endpoint, Event, Project


class FailureAlertPreference(models.Model):
    """A project owner explicitly opts in for their own verified account email."""

    project = models.OneToOneField(
        Project, on_delete=models.CASCADE, related_name="failure_alert_preference"
    )
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    enabled = models.BooleanField(default=False)
    go_last_sequence = models.PositiveBigIntegerField(default=0)
    go_history_gap = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class FailureAlertRateWindow(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    window_start = models.DateTimeField()
    reserved_count = models.PositiveSmallIntegerField(default=0)
    test_reserved = models.BooleanField(default=False)
    test_email_count = models.PositiveSmallIntegerField(default=0, db_default=0)
    paid_reserved_count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["project", "window_start"], name="alert_unique_project_hour"
            ),
        ]


class FailureAlertOutbox(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SENDING = "sending", "Sending"
        SENT = "sent", "Sent"
        SUPPRESSED = "suppressed", "Suppressed"
        EXHAUSTED = "exhausted", "Exhausted"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.OneToOneField(
        Event, on_delete=models.CASCADE, related_name="failure_alert", null=True
    )
    go_event_id = models.UUIDField(null=True)
    go_destination_id = models.UUIDField(null=True, editable=False)
    go_issue_http_status = models.PositiveSmallIntegerField(null=True, editable=False)
    issue_http_status = models.PositiveSmallIntegerField(null=True, blank=True)
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    recipient_email = models.EmailField(max_length=254)
    channel_kind = models.CharField(max_length=16, default="email", db_default="email")
    channel_revision = models.UUIDField(null=True, blank=True)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING
    )
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    lease_id = models.UUIDField(null=True, blank=True, editable=False)
    lease_until = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def http_issue_status(self):
        return self.issue_http_status if self.event_id is not None else self.go_issue_http_status

    @property
    def issue_destination_id(self):
        if self.event_id is not None:
            return self.event.endpoint_id
        return self.go_destination_id

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(issue_http_status__isnull=True)
                    | models.Q(
                        event__isnull=False, issue_http_status__gte=300, issue_http_status__lte=599
                    )
                ),
                name="alert_failure_issue_valid_status",
            ),
            models.CheckConstraint(
                condition=(models.Q(go_issue_http_status__isnull=True) | models.Q(
                    go_issue_http_status__gte=300, go_issue_http_status__lte=599,
                    go_event_id__isnull=False, go_destination_id__isnull=False,
                )), name="alert_go_issue_status_scope",
            ),
            models.CheckConstraint(
                condition=(models.Q(go_destination_id__isnull=True) | models.Q(
                    go_event_id__isnull=False,
                )), name="alert_go_destination_scope",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(event__isnull=False, go_event_id__isnull=True)
                    | models.Q(event__isnull=True, go_event_id__isnull=False)
                ),
                name="alert_one_failure_identity",
            ),
            models.UniqueConstraint(
                fields=["project", "go_event_id"], condition=models.Q(go_event_id__isnull=False),
                name="alert_unique_go_failure",
            ),
        ]
        indexes = [
            models.Index(
                fields=["status", "next_attempt_at"], name="alert_outbox_due_idx"
            ),
            models.Index(fields=["project", "created_at"], name="alert_failure_proj_time"),
        ]


class RecoveryAlertPreference(models.Model):
    project = models.OneToOneField(Project, on_delete=models.CASCADE)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    enabled = models.BooleanField(default=False)
    enabled_at = models.DateTimeField(null=True, blank=True)
    last_sequence = models.PositiveBigIntegerField(default=0)
    history_gap = models.BooleanField(default=False)


class RecoveryAlertOutbox(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    recipient_email = models.EmailField(max_length=254)
    channel_kind = models.CharField(max_length=16, default="email", db_default="email")
    channel_revision = models.UUIDField(null=True, blank=True)
    sequence = models.PositiveBigIntegerField(null=True)
    go_generation = models.PositiveBigIntegerField(null=True, editable=False)
    django_notice = models.OneToOneField(
        "DjangoDestinationRecoveryNotice", on_delete=models.CASCADE, null=True,
    )
    destination_id = models.UUIDField()
    kind = models.CharField(max_length=24)
    observed_at = models.DateTimeField()
    status = models.CharField(
        max_length=16, choices=FailureAlertOutbox.Status.choices,
        default=FailureAlertOutbox.Status.PENDING,
    )
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    lease_id = models.UUIDField(null=True, blank=True, editable=False)
    lease_until = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["project", "sequence"], name="alert_unique_recovery_sequence",
            ),
            models.UniqueConstraint(
                fields=["project", "destination_id", "go_generation"],
                condition=models.Q(go_generation__isnull=False),
                name="alert_unique_recovery_generation",
            ),
            models.CheckConstraint(
                condition=(models.Q(go_generation__isnull=True) | models.Q(
                    go_generation__gt=0, sequence__isnull=False,
                )),
                name="alert_recovery_generation_scope",
            ),
            models.CheckConstraint(
                condition=models.Q(kind__in=["circuit_opened", "delivery_recovered"]),
                name="alert_recovery_kind_valid",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(sequence__isnull=False, django_notice__isnull=True)
                    | models.Q(sequence__isnull=True, django_notice__isnull=False)
                ),
                name="alert_recovery_source_exactly_one",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "next_attempt_at"], name="alert_recovery_due_idx"),
            models.Index(fields=["project", "created_at"], name="alert_recovery_proj_time"),
        ]


class ProjectAlertPolicy(models.Model):
    """Shared included-notification admission budget, independent of event credits."""

    project = models.OneToOneField(Project, on_delete=models.CASCADE, primary_key=True)
    included_per_hour = models.PositiveSmallIntegerField(default=1)
    paid_alerts_enabled = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(included_per_hour__gte=1, included_per_hour__lte=5),
                name="alert_policy_included_range",
            ),
        ]


class WorkspaceAlertAdmissionLock(models.Model):
    """Serialize included notification reservations across a workspace."""

    account = models.OneToOneField(Account, on_delete=models.CASCADE, primary_key=True)


class NotificationCreditPack(models.Model):
    """Immutable purchased quantity with remaining unreserved credits."""
    record = models.OneToOneField(
        "controlplane.BillingRecord", on_delete=models.PROTECT, primary_key=True,
    )
    quantity = models.PositiveIntegerField()
    remaining = models.PositiveIntegerField(default=0)
    frozen = models.BooleanField(default=False)
    checkout_issued = models.BooleanField(default=False)
    provider_key_fingerprint = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="alert_pack_positive"),
            models.CheckConstraint(
                condition=models.Q(remaining__lte=models.F("quantity")),
                name="alert_pack_remaining_bound",
            ),
        ]


class NotificationCreditReservation(models.Model):
    """One immutable paid reservation per durable outbox identity."""
    outbox_id = models.UUIDField(primary_key=True)
    pack = models.ForeignKey(NotificationCreditPack, on_delete=models.PROTECT)
    project_id = models.UUIDField()
    reserved_at = models.DateTimeField(auto_now_add=True)


class ProjectNotificationChannel(models.Model):
    """One selected external delivery channel; email remains the default."""
    project = models.OneToOneField(Project, on_delete=models.CASCADE, primary_key=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    kind = models.CharField(
        max_length=16, choices=[("slack", "Slack"), ("webhook", "Custom webhook")],
    )
    revision = models.UUIDField(default=uuid.uuid4, editable=False)
    ciphertext = models.TextField()
    updated_at = models.DateTimeField(auto_now=True)


class FailureAlertIssueMute(models.Model):
    """Suppress one terminal HTTP failure family, not every destination alert."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    destination = models.ForeignKey("webhooks.Endpoint", on_delete=models.CASCADE)
    http_status = models.PositiveSmallIntegerField()
    ignored = models.BooleanField(default=False)
    snoozed_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["project", "destination", "http_status"], name="one_failure_mute_per_issue"
            ),
            models.CheckConstraint(
                condition=models.Q(http_status__gte=300, http_status__lte=599),
                name="failure_mute_valid_http_status",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(ignored=True, snoozed_until__isnull=True)
                    | models.Q(ignored=False, snoozed_until__isnull=False)
                ),
                name="failure_mute_one_mode",
            ),
        ]


class ProjectAlertChannelMode(models.Model):
    """The presence of this row switches a project to independent channels."""

    project = models.OneToOneField(Project, on_delete=models.CASCADE, primary_key=True)


class ProjectAlertChannel(models.Model):
    """Write-only credentials for one opt-in channel, isolated by owner."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    kind = models.CharField(max_length=16)
    enabled = models.BooleanField(default=False)
    revision = models.UUIDField(default=uuid.uuid4, editable=False)
    ciphertext = models.TextField(blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["project", "owner", "kind"], name="alert_channel_owner_kind",
            ),
            models.CheckConstraint(
                condition=models.Q(kind__in=[
                    "email", "webhook", "slack", "discord", "teams", "pagerduty",
                ]),
                name="alert_channel_kind_valid",
            ),
        ]


class AlertChannelDelivery(models.Model):
    """A retryable delivery for one immutable channel revision of a logical alert."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    failure = models.ForeignKey(FailureAlertOutbox, on_delete=models.CASCADE, null=True)
    recovery = models.ForeignKey(RecoveryAlertOutbox, on_delete=models.CASCADE, null=True)
    channel_kind = models.CharField(max_length=16)
    channel_revision = models.UUIDField()
    status = models.CharField(
        max_length=16, choices=FailureAlertOutbox.Status.choices,
        default=FailureAlertOutbox.Status.PENDING,
    )
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    lease_id = models.UUIDField(null=True, blank=True, editable=False)
    lease_until = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(failure__isnull=False, recovery__isnull=True)
                    | models.Q(failure__isnull=True, recovery__isnull=False)
                ),
                name="alert_channel_delivery_one_parent",
            ),
            models.UniqueConstraint(
                fields=["failure", "channel_kind"], name="alert_channel_delivery_once_failure",
            ),
            models.UniqueConstraint(
                fields=["recovery", "channel_kind"], name="alert_channel_delivery_once_recovery",
            ),
        ]
        indexes = [models.Index(
            fields=["status", "next_attempt_at"], name="alert_channel_delivery_due",
        )]

class DjangoRecoveryAuthority(models.Model):
    """Private enrollment for recording Django observations, not permission to send."""

    project = models.OneToOneField(Project, primary_key=True, on_delete=models.CASCADE)
    generation = models.UUIDField(default=uuid.uuid4, editable=False)
    enabled = models.BooleanField(default=False)


class DjangoDestinationRecoveryState(models.Model):
    """Private outcome fold for deliveries owned by the Django worker."""

    destination = models.OneToOneField(
        Endpoint, primary_key=True, on_delete=models.CASCADE,
    )
    destination_version = models.DateTimeField()
    authority_generation = models.UUIDField(null=True)
    latest_result_at = models.DateTimeField(null=True, blank=True)
    recent_unavailable = models.PositiveSmallIntegerField(default=0)
    outage_open = models.BooleanField(default=False)


class DjangoDestinationRecoveryNotice(models.Model):
    """An observation, not a circuit transition or a notification."""

    class Kind(models.TextChoices):
        DESTINATION_UNAVAILABLE = "destination_unavailable"
        DELIVERY_RECOVERED = "delivery_recovered"

    attempt = models.OneToOneField(DeliveryAttempt, on_delete=models.CASCADE)
    destination = models.ForeignKey(Endpoint, on_delete=models.CASCADE)
    destination_version = models.DateTimeField()
    authority_generation = models.UUIDField(null=True)
    observed_at = models.DateTimeField()
    kind = models.CharField(max_length=24, choices=Kind.choices)

    class Meta:
        indexes = [
            models.Index(
                fields=["destination", "observed_at"], name="alert_django_recovery_dest_at",
            ),
        ]


class IncidentAlertRule(models.Model):
    """Explicit owner-configured incident thresholds; no implicit default rule."""

    class Kind(models.TextChoices):
        FAILURE_RATE = "failure_rate_bps", "Failure rate (basis points)"
        BACKLOG_DEPTH = "backlog_depth", "Queued deliveries"
        BACKLOG_AGE = "backlog_age_seconds", "Oldest queued delivery (seconds)"
        LATENCY = "receiver_p95_ms", "Receiver p95 latency (milliseconds)"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.CASCADE, editable=False)
    destination = models.ForeignKey(Endpoint, on_delete=models.CASCADE, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    kind = models.CharField(max_length=24, choices=Kind.choices, editable=False)
    revision = models.PositiveBigIntegerField(default=1)
    enabled = models.BooleanField()
    enter_threshold = models.PositiveIntegerField()
    exit_threshold = models.PositiveIntegerField()
    window_seconds = models.PositiveIntegerField()
    min_samples = models.PositiveIntegerField()
    open_windows = models.PositiveSmallIntegerField()
    close_windows = models.PositiveSmallIntegerField()
    updated_at = models.DateTimeField(auto_now=True)
    # A due time becomes the lease expiry while a scheduler claim is live.
    # The database default preserves older writers during the rolling upgrade.
    observation_due_at = models.DateTimeField(
        default=timezone.now, db_default=Now(), editable=False,
    )
    observation_claim = models.UUIDField(null=True, editable=False)

    class Meta:
        indexes = [
            models.Index(
                fields=["observation_due_at", "id"],
                condition=models.Q(enabled=True, kind__in=["failure_rate_bps", "receiver_p95_ms"]),
                name="alert_incident_observation_due",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["project", "destination", "kind"], name="alert_incident_rule_scope",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    kind__in=["failure_rate_bps", "backlog_depth",
                              "backlog_age_seconds", "receiver_p95_ms"],
                    revision__gt=0, enter_threshold__gt=models.F("exit_threshold"),
                    window_seconds__gte=60, window_seconds__lte=3600,
                    min_samples__gte=1, min_samples__lte=1000000,
                    open_windows__gte=2, open_windows__lte=24,
                    close_windows__gte=2, close_windows__lte=24,
                ), name="alert_incident_rule_bounds",
            ),
        ]


class IncidentAlertState(models.Model):
    """One durable window cursor for the current rule and preference revision."""

    rule = models.OneToOneField(IncidentAlertRule, on_delete=models.CASCADE, primary_key=True)
    revision = models.PositiveBigIntegerField()
    authority_stamp = models.CharField(max_length=64)
    authority_since = models.DateTimeField()
    last_window_end = models.DateTimeField(null=True)
    generation = models.PositiveBigIntegerField(default=0)
    active = models.BooleanField(default=False)
    open_streak = models.PositiveSmallIntegerField(default=0)
    close_streak = models.PositiveSmallIntegerField(default=0)


class IncidentAlertOccurrence(models.Model):
    """Logical confirmed transition, not an external notification or payment."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    rule = models.ForeignKey(IncidentAlertRule, on_delete=models.CASCADE)
    revision = models.PositiveBigIntegerField()
    generation = models.PositiveBigIntegerField()
    authority_stamp = models.CharField(max_length=64, editable=False)
    phase = models.CharField(max_length=8, choices=[("opened", "Opened"), ("closed", "Closed")])
    window_end = models.DateTimeField()
    observed_at = models.DateTimeField()
    observed_value = models.PositiveIntegerField()
    sample_count = models.PositiveBigIntegerField()
    threshold = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["rule", "revision", "generation", "phase"],
                name="alert_incident_occurrence_once",
            ),
            models.CheckConstraint(
                condition=models.Q(revision__gt=0, generation__gt=0,
                                   phase__in=["opened", "closed"]),
                name="alert_incident_occurrence_valid",
            ),
        ]
