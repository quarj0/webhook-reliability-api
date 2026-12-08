import uuid

from django.conf import settings
from django.db import models

from apps.webhooks.models import Event, Project


class FailureAlertPreference(models.Model):
    """A project owner explicitly opts in for their own verified account email."""

    project = models.OneToOneField(
        Project, on_delete=models.CASCADE, related_name="failure_alert_preference"
    )
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    enabled = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class FailureAlertRateWindow(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    window_start = models.DateTimeField()
    reserved_count = models.PositiveSmallIntegerField(default=0)
    test_email_count = models.PositiveSmallIntegerField(default=0, db_default=0)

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
        Event, on_delete=models.CASCADE, related_name="failure_alert"
    )
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    recipient_email = models.EmailField(max_length=254)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING
    )
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    lease_id = models.UUIDField(null=True, blank=True, editable=False)
    lease_until = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["status", "next_attempt_at"], name="alert_outbox_due_idx"
            )
        ]
