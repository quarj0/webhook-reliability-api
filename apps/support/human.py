"""Authenticated customer side of the existing human ticket thread."""
from contextlib import suppress
from itertools import islice

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q
from django.utils.crypto import salted_hmac
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.models import AccountMembership

from .api import (
    HUMAN_INBOX_VERSION,
    bucket,
    redact_stored_text,
    redact_transcript_message,
    safe_text,
)
from .conversation_assistance import (
    conversation_project_scope,
    normalize_project_scope,
    readable_project_scope,
)
from .models import SupportConversation, SupportTicket, SupportTicketNote
from .tasks import enqueue_notifications, new_notification

ACTIVE = [SupportTicket.Status.OPEN, SupportTicket.Status.IN_PROGRESS]


def owned_tickets(user):
    # The ticket reference is not an access token. Recheck workspace membership.
    accounts = AccountMembership.objects.filter(
        user=user, is_active=True, account__is_active=True
    ).values("account_id")
    return SupportTicket.objects.filter(user=user, in_app=True).filter(
        Q(account__isnull=True, project__isnull=True)
        | Q(account_id__in=accounts, project__isnull=True)
        | Q(account_id__in=accounts, project__account_id=F("account_id"), project__is_active=True)
    )


def ticket_scope_is_readable(user, ticket, scope_cache=None):
    """Authorize every attached project, not just the ticket's selected workspace."""
    recorded = normalize_project_scope(ticket.attached_project_ids)
    if recorded is None:
        return False
    if ticket.conversation_id:
        conversation = ticket.conversation
        if conversation.user_id != user.pk:
            return False
        current = conversation_project_scope(conversation)
        if current is None:
            return False
        recorded = normalize_project_scope(sorted(set(recorded) | set(current)))
        if recorded is None:
            return False
    key = tuple(recorded)
    if scope_cache is None:
        return readable_project_scope(user, recorded)
    if key not in scope_cache:
        scope_cache[key] = readable_project_scope(user, recorded)
    return scope_cache[key]


PRESENCE_VERSION = 1
PRESENCE_TTL_SECONDS = 45


def presence_eligible(ticket):
    return (
        settings.SUPPORT_HUMAN_INBOX_ENABLED
        and ticket.in_app
        and not ticket.email_required
        and ticket.status in ACTIVE
        and ticket.user_id is not None
    )


def presence_cache_key(ticket):
    # No raw identifier is retained, and lifecycle changes invalidate old signals.
    return "support:presence:" + salted_hmac(
        "hookstride-ticket-presence",
        f"{ticket.pk}:{ticket.user_id}:{ticket.updated_at.isoformat()}",
        algorithm="sha256",
    ).hexdigest()


def staff_customer_presence(ticket):
    if not presence_eligible(ticket):
        return "unknown"
    try:
        if cache.get(presence_cache_key(ticket)) is not True:
            return "unknown"
    except Exception:
        return "unknown"
    owner = ticket.user
    if (
        owner is None
        or not owner.is_active
        or not owned_tickets(owner).filter(pk=ticket.pk).exists()
        or not ticket_scope_is_readable(owner, ticket)
    ):
        return "unknown"
    return "recent"


def readable_tickets(user, queryset):
    # Filter before pagination and unread counts; never leak hidden ticket subjects
    # or counts. Use bounded keyset batches instead of a named server-side cursor:
    # transaction-pooling PostgreSQL may assign a different connection to FETCH.
    scope_cache = {}
    ordered = queryset.select_related("conversation").order_by("-updated_at", "-pk")
    batch_size = 100
    before = None
    while True:
        batch = ordered
        if before is not None:
            updated_at, pk = before
            batch = batch.filter(Q(updated_at__lt=updated_at) |
                                 Q(updated_at=updated_at, pk__lt=pk))
        rows = list(batch[:batch_size])
        if not rows:
            return
        before = (rows[-1].updated_at, rows[-1].pk)
        for ticket in rows:
            if ticket_scope_is_readable(user, ticket, scope_cache):
                yield ticket
        if len(rows) < batch_size:
            return


def summary(ticket):
    return {
        "id": str(ticket.pk), "reference": ticket.reference,
        "subject": redact_stored_text(ticket.subject),
        "category": ticket.category, "status": ticket.status, "updated_at": ticket.updated_at,
        "email_required": ticket.email_required, "assigned": ticket.assigned_to_id is not None,
        "satisfaction": ticket.satisfaction, "unread": getattr(ticket, "unread", False),
    }


def with_unread(tickets):
    staff_replies = SupportTicketNote.objects.filter(
        ticket_id=OuterRef("pk"), is_public=True, is_customer=False,
    ).filter(
        Q(ticket__customer_read_at__isnull=True) | Q(created_at__gt=F("ticket__customer_read_at"))
    )
    return tickets.annotate(unread=Exists(staff_replies))


class CustomerHumanView(APIView):
    authentication_classes = [ControlPlaneTokenAuthentication]
    permission_classes = [IsAuthenticated]
    schema = None  # First-party support UI, not the public integration API.

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    def get(self, request, ticket_id=None):
        bucket(request, purpose="human-read", limit=180, window=60)
        tickets = with_unread(owned_tickets(request.user))
        if ticket_id is None:
            if request.query_params.get("unread") == "1":
                return Response({
                    "inbox_version": HUMAN_INBOX_VERSION,
                    "accepts_inbox_tickets": True,
                    "unread_count": sum(
                        1 for _ in readable_tickets(request.user, tickets.filter(unread=True))
                    ),
                })
            page = serializers.IntegerField(min_value=1, max_value=1000).run_validation(
                request.query_params.get("page", "1")
            )
            start = (page - 1) * 20
            rows = list(islice(
                readable_tickets(request.user, tickets.order_by("-updated_at", "-pk")),
                start, start + 21,
            ))
            return Response({"tickets": [summary(t) for t in rows[:20]],
                             "next_page": page + 1 if len(rows) > 20 else None})
        ticket = tickets.select_related("conversation").filter(pk=ticket_id).first()
        if not ticket or not ticket_scope_is_readable(request.user, ticket):
            raise NotFound("Ticket unavailable.")
        # Internal notes never enter the customer thread. No AI generation here.
        page = serializers.IntegerField(min_value=1, max_value=1000).run_validation(
            request.query_params.get("page", "1")
        )
        start = (page - 1) * 50
        notes = list(
            ticket.notes.filter(is_public=True).order_by("-created_at", "-pk")[start:start + 51]
        )
        transcript = []
        if ticket.conversation_id and page == 1:
            original = list(ticket.conversation.messages.order_by("-created_at", "-pk")[:40])
            for item in reversed(original):
                transcript.append({"id": str(item.pk), "role": item.role,
                                   "content": redact_transcript_message(item),
                                   "created_at": item.created_at})
        return Response({
            **summary(ticket), "description": redact_stored_text(ticket.description),
            **({"presence_version": PRESENCE_VERSION} if presence_eligible(ticket) else {}),
            "transcript": transcript,
            "transcript_attached": ticket.conversation_id is not None,
            "last_staff_message_id": next(
                (str(n.pk) for n in notes[:50] if not n.is_customer), None
            ),
            "messages": [{"id": str(n.pk), "role": "customer" if n.is_customer else "human",
                          "content": redact_stored_text(n.content), "created_at": n.created_at}
                         for n in reversed(notes[:50])],
            "next_page": page + 1 if len(notes) > 50 else None,
        })

    def post(self, request, ticket_id=None):
        if ticket_id is None:
            return Response({"detail": "Select a ticket."}, status=405)
        form = HumanMessageInput(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        action = data["action"]
        if action == "presence":
            bucket(request, purpose="human-presence", limit=20, window=60)
            ticket = owned_tickets(request.user).select_related("conversation").filter(
                pk=ticket_id,
            ).first()
            if (
                not ticket
                or not presence_eligible(ticket)
                or not ticket_scope_is_readable(request.user, ticket)
            ):
                raise NotFound("Ticket unavailable.")
            # Ephemeral activity is optional. Do not log customer action or identifiers.
            with suppress(Exception):
                cache.set(presence_cache_key(ticket), True, timeout=PRESENCE_TTL_SECONDS)
            return Response({"ok": True})
        if action == "read":
            bucket(request, purpose="human-receipt", limit=180, window=60)
        else:
            bucket(request, purpose="human-message", limit=30)
        content = safe_text(data["message"]) if action == "message" else ""
        with transaction.atomic():
            if action == "reopen":
                # Same lock order as ticket creation: conversation, then ticket.
                original = owned_tickets(request.user).filter(pk=ticket_id).values(
                    "conversation_id"
                ).first()
                if not original:
                    raise NotFound("Ticket unavailable.")
                if original["conversation_id"]:
                    SupportConversation.objects.select_for_update().filter(
                        pk=original["conversation_id"]
                    ).first()
            ticket = (
                owned_tickets(request.user).select_related("conversation")
                .select_for_update(of=("self",)).filter(pk=ticket_id).first()
            )
            if not ticket or not ticket_scope_is_readable(request.user, ticket):
                raise NotFound("Ticket unavailable.")
            if action == "read":
                note = ticket.notes.filter(pk=data["message_id"], is_public=True,
                    is_customer=False).first()
                if not note:
                    raise NotFound("Message unavailable.")
                if ticket.customer_read_at is None or note.created_at > ticket.customer_read_at:
                    ticket.customer_read_at = note.created_at
                    ticket.save(update_fields=["customer_read_at"])
                return Response({"read": True})
            if ticket.updated_at != data["version"]:
                return Response({"detail": "Conversation changed. Refresh before sending."},
                    status=409)
            if action == "rate":
                if (
                    ticket.status not in [
                        SupportTicket.Status.RESOLVED, SupportTicket.Status.CLOSED,
                    ]
                    or ticket.satisfaction is not None
                ):
                    return Response({"detail": "This ticket cannot be rated."}, status=409)
                ticket.satisfaction = data["rating"]
                ticket.save(update_fields=["satisfaction", "updated_at"])
                return Response(summary(ticket))
            if action == "reopen":
                if ticket.status != SupportTicket.Status.RESOLVED or ticket.email_required:
                    return Response({"detail": "This ticket cannot be reopened in chat."},
                        status=409)
                if ticket.conversation_id and SupportTicket.objects.filter(
                    conversation_id=ticket.conversation_id, in_app=True, status__in=ACTIVE
                ).exclude(pk=ticket.pk).exists():
                    return Response({
                        "detail": "Another active ticket already handles this conversation."},
                        status=409)
                ticket.status = SupportTicket.Status.OPEN
                ticket.satisfaction = None
                ticket.assigned_to = None
                ticket.resolution_at = None
                ticket.save(update_fields=[
                    "status", "satisfaction", "assigned_to", "resolution_at", "updated_at",
                ])
                if settings.SUPPORT_NOTIFICATION_EMAIL:
                    new_notification(ticket, "escalation", settings.SUPPORT_NOTIFICATION_EMAIL,
                                     "Hookstride ticket reopened " + ticket.reference,
                                     "A customer reopened " + ticket.reference
                                     + ". Review it in Ops.")
                    transaction.on_commit(enqueue_notifications)
                return Response(summary(ticket))
            if ticket.status not in ACTIVE or ticket.email_required:
                return Response({"detail": "This ticket is not accepting chat messages."},
                    status=409)
            SupportTicketNote.objects.create(ticket=ticket, author=request.user,
                                             content=content, is_public=True, is_customer=True)
            ticket.save(update_fields=["updated_at"])
            if settings.SUPPORT_NOTIFICATION_EMAIL:
                new_notification(ticket, "escalation", settings.SUPPORT_NOTIFICATION_EMAIL,
                                 "Hookstride support follow-up " + ticket.reference,
                                 "A customer sent a new message. Open Ops and review "
                                 + ticket.reference + ".")
                transaction.on_commit(enqueue_notifications)
        return Response(summary(ticket), status=201)


class HumanMessageInput(serializers.Serializer):
    action = serializers.ChoiceField(choices=["message", "read", "reopen", "rate", "presence"],
        default="message")
    message = serializers.CharField(min_length=1, max_length=4000, required=False)
    version = serializers.DateTimeField(required=False)
    message_id = serializers.IntegerField(min_value=1, max_value=9223372036854775807,
        required=False)
    rating = serializers.IntegerField(min_value=1, max_value=5, required=False)

    def validate(self, data):
        action = data["action"]
        required = {"message": {"message", "version"}, "read": {"message_id"},
                    "reopen": {"version"}, "rate": {"version", "rating"},
                    "presence": set()}[action]
        if action == "presence" and set(self.initial_data) != {"action"}:
            raise serializers.ValidationError("Presence accepts only the action field.")
        if not required.issubset(data):
            raise serializers.ValidationError("Missing required action fields.")
        return data
