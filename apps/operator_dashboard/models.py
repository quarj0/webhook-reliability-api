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
