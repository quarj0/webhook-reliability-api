"""First-party, mailbox-verified access to a single guest support thread."""

import re
import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .api import bucket, redact_stored_text, safe_text
from .guest_credentials import eligible, email_binding, session_digest, verification_code
from .human import ACTIVE, summary
from .models import SupportGuestAccess, SupportTicket, SupportTicketNote
from .tasks import enqueue_notifications, new_notification

CODE_LIFETIME = timedelta(minutes=15)
RESEND_DELAY = timedelta(minutes=1)
SESSION_LIFETIME = timedelta(days=7)
SESSION_PATTERN = re.compile(r"SupportGuest ([A-Za-z0-9_-]{43})")


class GuestStartInput(serializers.Serializer):
    email = serializers.EmailField(max_length=254)


class GuestVerifyInput(serializers.Serializer):
    code = serializers.RegexField(r"\A[0-9]{8}\Z")


class GuestSupportView(APIView):
    # This credential is not accepted by the account or project APIs.
    authentication_classes = []
    permission_classes = [AllowAny]
    schema = None

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response


def access_for(ticket_id, *, lock=False):
    rows = SupportGuestAccess.objects.select_related("ticket")
    if lock:
        rows = rows.select_for_update(of=("self",))
    guest = rows.filter(ticket_id=ticket_id).first()
    return guest if guest and eligible(guest) else None


class GuestSupportStartView(GuestSupportView):
    def post(self, request, ticket_id):
        bucket(request, purpose="guest-code-send", limit=12, window=900)
        form = GuestStartInput(data=request.data)
        form.is_valid(raise_exception=True)
        with transaction.atomic():
            guest = access_for(ticket_id, lock=True)
            now = timezone.now()
            if (
                guest and constant_time_compare(
                    guest.email_digest, email_binding(form.validated_data["email"]),
                ) and (
                    guest.challenge_requested_at is None
                    or guest.challenge_requested_at + RESEND_DELAY <= now
                )
            ):
                guest.challenge_nonce = uuid.uuid4()
                guest.challenge_requested_at = now
                guest.challenge_expires_at = now + CODE_LIFETIME
                guest.attempts = 0
                guest.verified_at = None
                guest.save(update_fields=[
                    "challenge_nonce", "challenge_requested_at", "challenge_expires_at",
                    "attempts", "verified_at",
                ])
                new_notification(
                    guest.ticket, "guest_access", guest.ticket.email,
                    "Verify your Hookstride support thread", str(guest.challenge_nonce),
                )
                transaction.on_commit(enqueue_notifications)
        # Neither recipient nor ticket existence is confirmed before mailbox verification.
        return Response({"detail": "If the details match, a verification code is on its way."},
                        status=202)


class GuestSupportVerifyView(GuestSupportView):
    def post(self, request, ticket_id):
        bucket(request, purpose="guest-code-verify", limit=40, window=900)
        form = GuestVerifyInput(data=request.data)
        form.is_valid(raise_exception=True)
        with transaction.atomic():
            guest = access_for(ticket_id, lock=True)
            now = timezone.now()
            if (
                guest and guest.challenge_nonce and guest.challenge_expires_at
                and guest.challenge_expires_at > now and guest.verified_at is None
                and guest.attempts < 5
            ):
                if constant_time_compare(
                    form.validated_data["code"],
                    verification_code(ticket_id, guest.challenge_nonce),
                ):
                    token = secrets.token_urlsafe(32)
                    guest.session_digest = session_digest(token)
                    guest.session_expires_at = now + SESSION_LIFETIME
                    guest.verified_at = now
                    guest.save(update_fields=[
                        "session_digest", "session_expires_at", "verified_at",
                    ])
                    return Response({
                        "guest_session": token, "expires_at": guest.session_expires_at,
                    })
                guest.attempts += 1
                guest.save(update_fields=["attempts"])
        return Response({"detail": "The verification code is invalid or expired."}, status=400)


class GuestReplyInput(serializers.Serializer):
    message = serializers.CharField(min_length=1, max_length=4000)
    version = serializers.DateTimeField()


def authorized_guest(request, ticket_id, *, lock=False):
    header = request.headers.get("Authorization", "")
    credential = SESSION_PATTERN.fullmatch(header) if len(header) < 100 else None
    guest = access_for(ticket_id, lock=lock) if credential else None
    if (
        not guest or not guest.session_expires_at or guest.session_expires_at <= timezone.now()
        or not constant_time_compare(guest.session_digest, session_digest(credential.group(1)))
    ):
        raise NotFound("Ticket unavailable.")
    return guest


class GuestSupportThreadView(GuestSupportView):
    def get(self, request, ticket_id):
        bucket(request, purpose="guest-thread-read", limit=180, window=60)
        ticket = authorized_guest(request, ticket_id).ticket
        page = serializers.IntegerField(min_value=1, max_value=1000).run_validation(
            request.query_params.get("page", "1"),
        )
        start = (page - 1) * 50
        notes = list(
            ticket.notes.filter(is_public=True).order_by("-created_at", "-pk")[start:start + 51]
        )
        return Response({
            **summary(ticket),
            "description": redact_stored_text(ticket.description),
            "can_reply": ticket.status in ACTIVE and not ticket.email_required,
            "messages": [
                {"id": str(note.pk), "role": "customer" if note.is_customer else "human",
                 "content": redact_stored_text(note.content), "created_at": note.created_at}
                for note in reversed(notes[:50])
            ],
            "next_page": page + 1 if len(notes) > 50 else None,
        })

    def post(self, request, ticket_id):
        bucket(request, purpose="guest-thread-reply", limit=30)
        form = GuestReplyInput(data=request.data)
        form.is_valid(raise_exception=True)
        # Check before acquiring the shared ticket lock; then repeat while acquiring it.
        authorized_guest(request, ticket_id)
        with transaction.atomic():
            ticket = SupportTicket.objects.select_for_update().filter(pk=ticket_id).first()
            guest = authorized_guest(request, ticket_id, lock=True)
            if ticket is None:
                raise NotFound("Ticket unavailable.")
            guest.ticket = ticket
            if not eligible(guest):
                raise NotFound("Ticket unavailable.")
            if ticket.updated_at != form.validated_data["version"]:
                return Response({"detail": "Conversation changed. Refresh before sending."},
                                status=409)
            if ticket.status not in ACTIVE or ticket.email_required:
                return Response({"detail": "This ticket is not accepting chat messages."},
                                status=409)
            SupportTicketNote.objects.create(
                ticket=ticket, author=None, guest_author=True, is_customer=True, is_public=True,
                content=safe_text(form.validated_data["message"]),
            )
            ticket.waiting_on_customer = False
            ticket.save(update_fields=["updated_at", "waiting_on_customer"])
            if settings.SUPPORT_NOTIFICATION_EMAIL:
                new_notification(
                    ticket, "escalation", settings.SUPPORT_NOTIFICATION_EMAIL,
                    "Hookstride guest support follow-up " + ticket.reference,
                    "A verified guest sent a message. Open Ops and review "
                    + ticket.reference + ".",
                )
                transaction.on_commit(enqueue_notifications)
        return Response(summary(ticket), status=201)
