"""Design adapter for the new Ops inbox; preserve existing ticket ownership and outbox."""

from django.db.models import Q
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.support.api import redact_stored_text, redact_transcript_message
from apps.support.models import SupportTicket

from .desk import StaffOpsView, TicketView, audit, choice, page

ACTIVE_STATUS = Q(status__in=(SupportTicket.Status.OPEN, SupportTicket.Status.IN_PROGRESS))
AWAITING_HUMAN = Q(status=SupportTicket.Status.OPEN, assigned_to__isnull=True, in_app=True)
WAITING_ON_USER = ACTIVE_STATUS & Q(waiting_on_customer=True)
SINGLE_STATUS = {
    "awaiting_human": AWAITING_HUMAN & ~WAITING_ON_USER,
    "open": ACTIVE_STATUS & ~AWAITING_HUMAN & ~WAITING_ON_USER,
    "waiting_on_user": WAITING_ON_USER,
    "resolved": Q(status__in=(SupportTicket.Status.RESOLVED, SupportTicket.Status.CLOSED)),
}


def _text(value):
    return redact_stored_text(value) if value else ""


def _display_name(user):
    if not user:
        return None
    return _text(user.get_full_name() or user.get_username())


def _tickets():
    return (
        SupportTicket.objects.select_related(
            "account",
            "assigned_to",
        )
        .defer("description", "email")
        .order_by("-updated_at", "-pk")
    )


def _thread(ticket, *, detail=False):
    status = {
        SupportTicket.Status.RESOLVED: "resolved",
        SupportTicket.Status.CLOSED: "resolved",
    }.get(ticket.status, "open")
    if (
        ticket.status == SupportTicket.Status.OPEN
        and ticket.assigned_to_id is None
        and ticket.in_app
    ):
        status = "awaiting_human"
    if status != "resolved" and ticket.waiting_on_customer:
        status = "waiting_on_user"
    return {
        "id": str(ticket.pk),
        "reference": ticket.reference,
        "version": ticket.updated_at,
        "ws": _text(ticket.account.name) if ticket.account_id else None,
        "slug": ticket.account.slug if ticket.account_id else None,
        "subject": _text(ticket.subject),
        "priority": ticket.priority,
        "status": status,
        "closed": ticket.status == SupportTicket.Status.CLOSED,
        "ticket_state": ticket.status,
        "assignedTo": _display_name(ticket.assigned_to),
        "age": ticket.updated_at,
        # These aren't measured by the inbox. Never turn missing information
        # into a Free plan, an offline signal, or a zero quota balance.
        "plan": None,
        "quotaPct": None,
        "flexRemaining": None,
        "userOnline": None,
        "offlineEmailAvailable": False,
        "unread": None,
        "recentContext": [],
        "userName": _display_name(ticket.user) if detail else None,
        "userEmail": ticket.email if detail else None,
        "messages": [],
    }


class OpsSupportView(StaffOpsView):
    def get(self, request):
        queryset = _tickets()
        selected_status = choice(request, "status", SINGLE_STATUS)
        if selected_status:
            queryset = queryset.filter(SINGLE_STATUS[selected_status])
        priority = choice(request, "priority", SupportTicket.Priority.values)
        if priority:
            queryset = queryset.filter(priority=priority)
        assignment = choice(request, "assignment", {"mine", "unassigned"})
        if assignment == "mine":
            queryset = queryset.filter(assigned_to=request.user)
        elif assignment == "unassigned":
            queryset = queryset.filter(assigned_to__isnull=True)
        rows, next_page = page(queryset, request)
        return Response({"threads": [_thread(ticket) for ticket in rows], "next_page": next_page})


class OpsSupportActionInput(serializers.Serializer):
    version = serializers.DateTimeField()
    action = serializers.ChoiceField(choices=("claim", "priority", "resolve", "reopen"))
    priority = serializers.ChoiceField(choices=SupportTicket.Priority.values, required=False)
    reason = serializers.CharField(max_length=1000, required=False)

    def validate(self, attrs):
        required = {"version", "action"}
        if attrs["action"] == "priority":
            required.add("priority")
        if attrs["action"] == "reopen":
            required.add("reason")
        if set(self.initial_data) != required:
            raise ValidationError("Invalid ticket action fields.")
        return attrs


class OpsSupportThreadView(TicketView):
    def get(self, request, ticket_id):
        ticket = _tickets().select_related("user").defer(None).filter(pk=ticket_id).first()
        if not ticket:
            raise NotFound("Ticket not found.")
        notes = list(ticket.notes.select_related("author").order_by("-created_at", "-pk")[:51])
        chat = (
            list(ticket.conversation.messages.order_by("-created_at", "-pk")[:41])
            if ticket.conversation_id
            else []
        )
        messages = [
            (
                message.created_at,
                {
                    "id": "chat-" + str(message.pk),
                    "sender": "user" if message.role == "user" else "bot",
                    "time": message.created_at,
                    "body": redact_transcript_message(message),
                },
            )
            for message in chat[:40]
        ]
        messages.extend(
            (
                note.created_at,
                {
                    "id": "note-" + str(note.pk),
                    "sender": "user" if note.is_customer else "agent" if note.is_public else "note",
                    "name": _display_name(note.author),
                    "time": note.created_at,
                    "body": _text(note.content),
                },
            )
            for note in notes[:50]
        )
        if ticket.description:
            messages.append(
                (
                    ticket.created_at,
                    {
                        "id": "ticket-" + str(ticket.pk),
                        "sender": "user",
                        "time": ticket.created_at,
                        "body": _text(ticket.description),
                    },
                )
            )
        audit(request.user, ticket, "ticket.view")
        return Response(
            {
                **_thread(ticket, detail=True),
                "messages": [
                    entry for _, entry in sorted(messages, key=lambda row: (row[0], row[1]["id"]))
                ],
                "messages_truncated": len(notes) > 50 or len(chat) > 40,
            }
        )

    def authorize_update(self, request, ticket, data):
        action = data["action"]
        terminal = ticket.status in (SupportTicket.Status.RESOLVED, SupportTicket.Status.CLOSED)
        if terminal != (action == "reopen"):
            raise PermissionDenied("This action is not allowed in the current ticket state.")
        if action != "claim" and (
            ticket.assigned_to_id != request.user.pk and not request.user.is_superuser
        ):
            raise PermissionDenied("Only the assigned operator can update this ticket.")

    def post(self, request, ticket_id):
        form = OpsSupportActionInput(data=request.data)
        form.is_valid(raise_exception=True)
        value = form.validated_data
        action = value["action"]
        update = {"version": value["version"], "reply": False, "action": action}
        if action == "claim":
            update["assignment"] = "claim"
        elif action == "priority":
            update["priority"] = value["priority"]
        elif action == "resolve":
            update["status"] = SupportTicket.Status.RESOLVED
        else:
            update.update(status=SupportTicket.Status.OPEN, note=value["reason"])
        return _versioned(self.apply_update(request, ticket_id, update))


def _versioned(response):
    if response.status_code == 200:
        response.data = {
            "id": response.data["id"],
            "version": response.data["updated_at"],
            **({"emailOutcome": response.data["emailOutcome"]}
                if "emailOutcome" in response.data else {}),
        }
    return response


class OpsReplyInput(serializers.Serializer):
    version = serializers.DateTimeField()
    body = serializers.CharField(max_length=4000)
    isNote = serializers.BooleanField()
    emailIfOffline = serializers.BooleanField(required=False)

    def validate(self, attrs):
        fields = {"version", "body", "isNote"}
        if set(self.initial_data) not in (fields, fields | {"emailIfOffline"}):
            raise ValidationError("Provide version, body, isNote and optional emailIfOffline.")
        if attrs["isNote"] and attrs.get("emailIfOffline"):
            raise ValidationError("Private notes cannot notify customers.")
        return attrs


class OpsSupportReplyView(TicketView):
    http_method_names = ["post", "options"]

    def authorize_update(self, request, ticket, data):
        if ticket.status in (SupportTicket.Status.RESOLVED, SupportTicket.Status.CLOSED):
            raise PermissionDenied("Reopen this ticket before adding a message.")
        if ticket.assigned_to_id not in (None, request.user.pk) and not request.user.is_superuser:
            raise PermissionDenied("Only the assigned operator can write to this ticket.")
        if data["reply"] and ticket.assigned_to_id is None:
            data["assignment"] = "claim"

    def post(self, request, ticket_id):
        form = OpsReplyInput(data=request.data)
        form.is_valid(raise_exception=True)
        value = form.validated_data
        # Use the existing locked ticket-version check and notification outbox.
        # Customer replies on an unassigned ticket claim it atomically.
        update = {
            "version": value["version"],
            "note": value["body"],
            "reply": not value["isNote"],
        }
        if "emailIfOffline" in value:
            update["emailIfOffline"] = value["emailIfOffline"]
        return _versioned(self.apply_update(request, ticket_id, update))
