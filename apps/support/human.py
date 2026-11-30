"""Authenticated customer side of the existing human ticket thread."""
from django.conf import settings
from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.models import AccountMembership
from .api import SECRET_RE, bucket, safe_text
from .policy import PRIVATE_REPLY, is_safe_answer
from .models import SupportMessage, SupportTicket, SupportTicketNote
from .tasks import enqueue_notifications, new_notification


ACTIVE = [SupportTicket.Status.OPEN, SupportTicket.Status.IN_PROGRESS]


def owned_tickets(user):
    # The ticket reference is not an access token. Recheck workspace membership.
    from django.db.models import Q

    accounts = AccountMembership.objects.filter(user=user).values("account_id")
    return SupportTicket.objects.filter(user=user, in_app=True).filter(
        Q(account__isnull=True, project__isnull=True)
        | Q(account_id__in=accounts, project__isnull=True)
        | Q(account_id__in=accounts, project__account_id__in=accounts)
    )


def summary(ticket):
    return {
        "id": str(ticket.pk), "reference": ticket.reference, "subject": ticket.subject,
        "category": ticket.category, "status": ticket.status, "updated_at": ticket.updated_at,
        "email_required": ticket.email_required, "assigned": ticket.assigned_to_id is not None,
    }


class CustomerHumanView(APIView):
    authentication_classes = [ControlPlaneTokenAuthentication]
    permission_classes = [IsAuthenticated]

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    def get(self, request, ticket_id=None):
        bucket(request, purpose="human-read", limit=180, window=60)
        tickets = owned_tickets(request.user)
        if ticket_id is None:
            page = serializers.IntegerField(min_value=1, max_value=1000).run_validation(
                request.query_params.get("page", "1")
            )
            start = (page - 1) * 20
            rows = list(tickets.order_by("-updated_at", "-pk")[start:start + 21])
            return Response({"tickets": [summary(t) for t in rows[:20]],
                             "next_page": page + 1 if len(rows) > 20 else None})
        ticket = tickets.filter(pk=ticket_id).first()
        if not ticket:
            raise NotFound("Ticket unavailable.")
        # Internal notes never enter the customer thread. No AI generation here.
        page = serializers.IntegerField(min_value=1, max_value=1000).run_validation(
            request.query_params.get("page", "1")
        )
        start = (page - 1) * 50
        notes = list(ticket.notes.filter(is_public=True).order_by("-created_at", "-pk")[start:start + 51])
        transcript = []
        if ticket.conversation_id and page == 1:
            original = list(ticket.conversation.messages.order_by("-created_at", "-pk")[:40])
            for item in reversed(original):
                unsafe = SECRET_RE.search(item.content) or (
                    item.role == SupportMessage.Role.ASSISTANT and not is_safe_answer(item.content)
                )
                transcript.append({"id": str(item.pk), "role": item.role,
                                   "content": PRIVATE_REPLY if unsafe else item.content,
                                   "created_at": item.created_at})
        return Response({
            **summary(ticket), "description": ticket.description, "transcript": transcript,
            "transcript_attached": ticket.conversation_id is not None,
            "messages": [{"id": str(n.pk), "role": "customer" if n.is_customer else "human",
                          "content": n.content, "created_at": n.created_at} for n in reversed(notes[:50])],
            "next_page": page + 1 if len(notes) > 50 else None,
        })

    def post(self, request, ticket_id=None):
        if ticket_id is None:
            return Response({"detail": "Select a ticket."}, status=405)
        bucket(request, purpose="human-message", limit=30)
        form = HumanMessageInput(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        content = safe_text(data["message"])
        with transaction.atomic():
            ticket = owned_tickets(request.user).select_for_update(of=("self",)).filter(pk=ticket_id).first()
            if not ticket:
                raise NotFound("Ticket unavailable.")
            if ticket.status not in ACTIVE or ticket.email_required:
                return Response({"detail": "This ticket is not accepting chat messages."}, status=409)
            if ticket.updated_at != data["version"]:
                return Response({"detail": "Conversation changed. Refresh before sending."}, status=409)
            SupportTicketNote.objects.create(ticket=ticket, author=request.user,
                                             content=content, is_public=True, is_customer=True)
            ticket.save(update_fields=["updated_at"])
            if settings.SUPPORT_NOTIFICATION_EMAIL:
                new_notification(ticket, "escalation", settings.SUPPORT_NOTIFICATION_EMAIL,
                                 "Hookstride support follow-up " + ticket.reference,
                                 "A customer sent a new message. Open Ops and review " + ticket.reference + ".")
                transaction.on_commit(enqueue_notifications)
        return Response(summary(ticket), status=201)


class HumanMessageInput(serializers.Serializer):
    message = serializers.CharField(min_length=1, max_length=4000)
    version = serializers.DateTimeField()
