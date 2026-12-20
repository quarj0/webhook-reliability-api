"""Operator-owned commercial policy proposals, separate from live entitlements."""
from django.db import models


class CommercialPolicy(models.Model):
    id = models.PositiveSmallIntegerField(default=1, editable=False, primary_key=True)
    revision = models.PositiveBigIntegerField(default=1)
    configuration = models.JSONField()
    updated_at = models.DateTimeField(auto_now=True)


class OpsIncident(models.Model):
    """An operator-recorded incident; not a public status-page publication."""

    class Severity(models.TextChoices):
        MINOR = "minor", "Minor"
        MAJOR = "major", "Major"
        CRITICAL = "critical", "Critical"

    class Status(models.TextChoices):
        INVESTIGATING = "investigating", "Investigating"
        IDENTIFIED = "identified", "Identified"
        MONITORING = "monitoring", "Monitoring"
        RESOLVED = "resolved", "Resolved"

    id = models.UUIDField(primary_key=True, editable=False)
    title = models.CharField(max_length=160)
    component = models.CharField(max_length=120)
    severity = models.CharField(max_length=12, choices=Severity.choices)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.INVESTIGATING)
    started_at = models.DateTimeField(auto_now_add=True)
    version = models.PositiveIntegerField(default=1)


class OpsIncidentUpdate(models.Model):
    incident = models.ForeignKey(OpsIncident, on_delete=models.CASCADE, related_name="updates")
    status = models.CharField(max_length=16, choices=OpsIncident.Status.choices)
    message = models.CharField(max_length=2000)
    actor_id = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)


class OpsMaintenance(models.Model):
    id = models.UUIDField(primary_key=True, editable=False)
    title = models.CharField(max_length=160)
    component = models.CharField(max_length=120)
    window_start = models.DateTimeField()
    window_end = models.DateTimeField()
    message = models.CharField(max_length=2000)
    completed_at = models.DateTimeField(null=True)


class OpsRefundReview(models.Model):
    """A private review decision, never a monetary or entitlement action."""

    class Decision(models.TextChoices):
        APPROVED = "approved", "Approved for reconciliation"
        REVIEWED = "reviewed", "Reviewed"
        DISMISSED = "dismissed", "Dismissed from Ops review"

    refund = models.ForeignKey(
        "controlplane.BillingRefund", on_delete=models.CASCADE, related_name="ops_reviews",
    )
    version = models.PositiveIntegerField()
    provider_updated_at = models.DateTimeField()
    decision = models.CharField(max_length=12, choices=Decision.choices)
    note = models.CharField(max_length=500)
    actor_id = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["refund", "version"], name="ops_refund_review_version")
        ]


class OpsFlexGrant(models.Model):
    """A workspace-scoped, idempotent operator credit grant receipt."""

    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    subscription_id = models.UUIDField()
    request_id = models.UUIDField()
    units = models.PositiveIntegerField()
    balance_after = models.PositiveIntegerField()
    reason = models.CharField(max_length=500)
    actor_id = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "request_id"], name="ops_flex_grant_workspace_request",
            ),
        ]


class OpsFreeQuotaOverride(models.Model):
    """A historical receipt for a time-bounded authoritative Free quota override."""

    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    request_id = models.UUIDField()
    month = models.DateField()
    old_quota = models.PositiveBigIntegerField()
    new_quota = models.PositiveBigIntegerField()
    reason = models.CharField(max_length=500)
    actor_id = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "request_id"], name="ops_quota_override_workspace_request",
            ),
        ]


class OpsStatusPublication(models.Model):
    """A durable attempt fence for public writes without provider idempotency."""

    class State(models.TextChoices):
        PENDING = "pending", "Dispatch pending or interrupted"
        CONFIRMED = "confirmed", "Provider confirmed"
        UNCERTAIN = "uncertain", "Verify with provider before retry"

    kind = models.CharField(max_length=12)
    record_id = models.UUIDField()
    version = models.PositiveIntegerField()
    actor_id = models.PositiveBigIntegerField()
    request_digest = models.CharField(max_length=64)
    page_id = models.CharField(max_length=20)
    resource_id = models.CharField(max_length=20)
    report_id = models.CharField(max_length=20, blank=True)
    state = models.CharField(max_length=12, choices=State.choices, default=State.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["kind", "record_id", "version"], name="ops_publication_revision_unique",
            )
        ]


class OpsRuntimeHoldChange(models.Model):
    """Versioned record of a Django-only, backlog-preserving runtime action."""

    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    request_id = models.UUIDField()
    destination_id = models.UUIDField(null=True)
    hold_version = models.PositiveBigIntegerField()
    action = models.CharField(max_length=24)
    reason = models.CharField(max_length=500)
    actor_id = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "request_id"], name="ops_runtime_hold_workspace_request",
            ),
        ]


class OpsGoDestinationHoldRequest(models.Model):
    """Durable intent; a database row alone is never proof of an applied hold."""

    class Action(models.TextChoices):
        PAUSE = "pause_destination", "Pause destination"
        RESUME = "resume_destination", "Resume destination"

    action = models.CharField(max_length=20, choices=Action.choices, default=Action.PAUSE)
    expected_hold_version = models.PositiveBigIntegerField(default=0)
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    project = models.ForeignKey("webhooks.Project", on_delete=models.CASCADE)
    destination = models.ForeignKey("webhooks.Endpoint", on_delete=models.CASCADE)
    allocation = models.ForeignKey("billing.WorkspaceGoAllocation", on_delete=models.CASCADE)
    target_id = models.UUIDField()
    handoff_epoch = models.UUIDField()
    allocation_epoch = models.PositiveBigIntegerField()
    request_id = models.UUIDField()
    actor_id = models.PositiveBigIntegerField()
    reason = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)
    fence_confirmed_at = models.DateTimeField(null=True)
    fence_version = models.PositiveBigIntegerField(null=True)
    confirmed_delivery_epoch = models.PositiveBigIntegerField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(fence_confirmed_at__isnull=True, fence_version__isnull=True,
                             confirmed_delivery_epoch__isnull=True)
                    | models.Q(fence_confirmed_at__isnull=False, fence_version__isnull=False,
                               fence_version__gt=0, confirmed_delivery_epoch__isnull=False,
                               confirmed_delivery_epoch__gt=0)
                ),
                name="ops_go_hold_complete_fence_receipt",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(action="pause_destination")
                    | models.Q(action="resume_destination", expected_hold_version__gt=0)
                ),
                name="ops_go_hold_expected_action_version",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(fence_version__isnull=True)
                    | models.Q(fence_version=models.F("expected_hold_version") + 1)
                ),
                name="ops_go_hold_next_confirmed_version",
            ),
            models.UniqueConstraint(
                fields=["destination", "fence_version"], name="ops_go_hold_unique_version",
            ),
            models.UniqueConstraint(
                fields=["workspace", "request_id"], name="ops_go_hold_workspace_request",
            ),
            models.UniqueConstraint(
                fields=["destination"], condition=models.Q(fence_confirmed_at__isnull=True),
                name="ops_go_hold_one_pending_destination",
            ),
        ]


class OpsGoWorkspaceHoldRequest(models.Model):
    """Scoped workspace hold operation with immutable completed receipt history."""

    class Action(models.TextChoices):
        SUSPEND = "suspend_workspace", "Suspend workspace"
        RESTORE = "restore_workspace", "Restore workspace"

    action = models.CharField(max_length=20, choices=Action.choices, default=Action.SUSPEND)
    expected_hold_version = models.PositiveBigIntegerField(default=0)
    account_activation_revision = models.PositiveBigIntegerField(null=True)
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    allocation = models.ForeignKey("billing.WorkspaceGoAllocation", on_delete=models.CASCADE)
    target_id = models.UUIDField()
    handoff_epoch = models.UUIDField()
    allocation_epoch = models.PositiveBigIntegerField()
    project_ids = models.JSONField()
    request_id = models.UUIDField()
    actor_id = models.PositiveBigIntegerField()
    reason = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)
    go_fenced_at = models.DateTimeField(null=True)
    go_hold_version = models.PositiveBigIntegerField(null=True)
    delivery_epoch = models.PositiveBigIntegerField(null=True)
    django_hold_id = models.PositiveBigIntegerField(null=True)
    coordinated_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "request_id"], name="ops_go_workspace_request_id",
            ),
            models.UniqueConstraint(
                fields=["workspace", "go_hold_version"], name="ops_go_workspace_unique_version",
            ),
            models.UniqueConstraint(
                fields=["workspace"], condition=models.Q(coordinated_at__isnull=True),
                name="ops_go_workspace_one_pending",
            ),
            models.CheckConstraint(
                condition=(models.Q(action="suspend_workspace")
                           | models.Q(action="restore_workspace", expected_hold_version__gt=0)),
                name="ops_go_workspace_action_version",
            ),
            models.CheckConstraint(
                condition=(models.Q(go_hold_version__isnull=True)
                           | models.Q(go_hold_version=models.F("expected_hold_version") + 1)),
                name="ops_go_workspace_next_version",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(go_fenced_at__isnull=True, go_hold_version__isnull=True,
                             delivery_epoch__isnull=True, django_hold_id__isnull=True,
                             coordinated_at__isnull=True)
                    | models.Q(go_fenced_at__isnull=False, go_hold_version__isnull=False,
                               delivery_epoch__isnull=False, django_hold_id__isnull=False,
                               coordinated_at__isnull=False, go_hold_version__gt=0,
                               delivery_epoch__gt=0, django_hold_id__gt=0)
                ),
                name="ops_go_workspace_complete_receipt",
            ),
        ]
