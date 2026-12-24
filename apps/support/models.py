import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.webhooks.models import Account, Project


class SupportConversation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    account = models.ForeignKey(Account, null=True, blank=True, on_delete=models.SET_NULL)
    project = models.ForeignKey(Project, null=True, blank=True, on_delete=models.SET_NULL)
    prompt_tokens = models.PositiveIntegerField(default=0)
    completion_tokens = models.PositiveIntegerField(default=0)
    # Stable, non-secret candidate IDs for a pending Support selection.
    lookup_context = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class SupportMessage(models.Model):
    class Role(models.TextChoices):
        USER = "user", "User"
        ASSISTANT = "assistant", "Assistant"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    conversation = models.ForeignKey(
        SupportConversation, on_delete=models.CASCADE, related_name="messages"
    )
    role = models.CharField(max_length=12, choices=Role.choices)
    content = models.TextField()
    references = models.JSONField(default=list, blank=True)
    feedback = models.SmallIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


class SupportTicket(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        IN_PROGRESS = "in_progress", "In Progress"
        RESOLVED = "resolved", "Resolved"
        CLOSED = "closed", "Closed"

    class Category(models.TextChoices):
        TECHNICAL = "technical", "Technical"
        BILLING = "billing", "Billing"
        REFUND = "refund", "Refund"
        DISPUTE = "dispute", "Payment dispute"
        SECURITY = "security", "Security"
        ACCOUNT = "account", "Account access"
        OTHER = "other", "Other"

    class Priority(models.TextChoices):
        NORMAL = "normal", "Normal"
        HIGH = "high", "High"
        URGENT = "urgent", "Urgent"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    account = models.ForeignKey(Account, null=True, blank=True, on_delete=models.SET_NULL)
    project = models.ForeignKey(Project, null=True, blank=True, on_delete=models.SET_NULL)
    conversation = models.ForeignKey(
        SupportConversation, null=True, blank=True, on_delete=models.SET_NULL
    )
    email = models.EmailField()
    subject = models.CharField(max_length=160)
    description = models.TextField()
    category = models.CharField(max_length=20, choices=Category.choices)
    priority = models.CharField(
        max_length=10, choices=Priority.choices, default=Priority.NORMAL
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="assigned_support_tickets",
    )
    in_app = models.BooleanField(default=False)
    transcript_shared = models.BooleanField(default=True)
    email_required = models.BooleanField(default=False)
    # Keep tenant authorization provenance if the attached chat is deleted.
    attached_project_ids = models.JSONField(default=list, null=True, blank=True)
    customer_read_at = models.DateTimeField(null=True, blank=True)
    satisfaction = models.PositiveSmallIntegerField(null=True, blank=True)
    resolution_at = models.DateTimeField(null=True, blank=True)
    recovery_state = models.CharField(max_length=20, blank=True, default="")
    # Triage-only metadata. Neither a hold nor an operator note proves identity.
    recovery_evidence_requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+",
    )
    recovery_hold_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+",
    )
    recovery_hold_until = models.DateTimeField(null=True)
    notification_sent_at = models.DateTimeField(null=True, blank=True)
    confirmation_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def reference(self):
        return "HS-" + self.id.hex[:12].upper()

    class Meta:
        ordering = ["-created_at"]


class SupportHandoffReceipt(models.Model):
    """Committed request identity survives voluntary AI transcript deletion."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    request_id = models.UUIDField()
    requested_conversation_id = models.UUIDField(null=True)
    ticket = models.ForeignKey(SupportTicket, null=True, on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "request_id"], name="support_handoff_request_per_user",
            )
        ]


class SupportGuestAccess(models.Model):
    """Opted-in guest ticket; access is never inferred by matching an email."""

    ticket = models.OneToOneField(
        SupportTicket, on_delete=models.CASCADE, primary_key=True, related_name="guest_access"
    )
    email_digest = models.CharField(max_length=64)
    challenge_nonce = models.UUIDField(null=True)
    challenge_requested_at = models.DateTimeField(null=True)
    challenge_expires_at = models.DateTimeField(null=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    verified_at = models.DateTimeField(null=True)
    session_digest = models.CharField(max_length=64, blank=True)
    session_expires_at = models.DateTimeField(null=True)


class SupportEmailOutbox(models.Model):
    ticket = models.ForeignKey(
        SupportTicket, on_delete=models.CASCADE, related_name="notifications"
    )
    kind = models.CharField(max_length=20)
    recipient = models.EmailField()
    subject = models.CharField(max_length=180)
    body = models.TextField()
    sent_at = models.DateTimeField(null=True, blank=True)
    # Retry only eligible unsent notices; poison recipients cannot block the queue.
    attempt_count = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    failed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


class SupportTicketNote(models.Model):
    ticket = models.ForeignKey(
        SupportTicket, on_delete=models.CASCADE, related_name="notes"
    )
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)
    guest_author = models.BooleanField(default=False, db_default=False)
    content = models.TextField()
    is_public = models.BooleanField(default=False)
    is_customer = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(author__isnull=False, guest_author=False)
                | models.Q(
                    author__isnull=True, guest_author=True, is_customer=True, is_public=True,
                ),
                name="support_note_verified_actor",
            ),
        ]


class SupportActionApproval(models.Model):
    """One-use, project-scoped approval for an explicitly reviewed UI action."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    project = models.ForeignKey(Project, null=True, blank=True, on_delete=models.PROTECT)
    action = models.CharField(max_length=40)
    payload_digest = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["project", "created_at"], name="sup_action_project_idx"),
        ]


class SupportAnnouncement(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=120)
    message = models.CharField(max_length=1000)
    published_at = models.DateTimeField()
    expires_at = models.DateTimeField(db_index=True)
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
