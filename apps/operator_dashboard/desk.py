"""Human customer operations. Never use customer tokens or return credential material."""
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone
from rest_framework import serializers
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import APIException, NotFound, PermissionDenied
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.controlplane.models import (
    AccountMembership,
    BillingRecord,
    BillingRefund,
    ProjectSubscription,
)
from apps.support.api import (
    SupportRateLimitUnavailable,
    bucket,
    redact_stored_text,
    redact_transcript_message,
    safe_text,
)
from apps.support.diagnostics import classify_delivery_attempt
from apps.support.lifecycle import conflicting_handover, is_automatic_handoff, lock_staff_ticket
from apps.support.models import SupportTicket, SupportTicketNote
from apps.support.tasks import enqueue_notifications, new_notification, reply_notification_body
from apps.webhooks.models import Account, DeliveryAttempt, Event, Project

from . import go_diagnostics
from .access import AccessUnavailable, operator_email


class OperatorAuthenticationUnavailable(APIException):
    status_code = 503
    default_detail = "Operator authentication temporarily unavailable."


class OperatorRateLimitUnavailable(APIException):
    status_code = 503
    default_detail = "Operator rate limiter temporarily unavailable."


class OperatorStaffAuthentication(BaseAuthentication):
    def authenticate(self, request):
        try:
            email = operator_email(request.headers.get("X-Hookstride-Operator-Assertion", ""))
        except AccessUnavailable:
            raise OperatorAuthenticationUnavailable from None
        if not email:
            raise PermissionDenied("Operator access required.")
        matches = list(get_user_model().objects.filter(email__iexact=email)[:2])
        if len(matches) != 1 or not matches[0].is_active or not matches[0].is_staff:
            raise PermissionDenied("A unique active staff account is required.")
        return matches[0], None


class StaffOpsView(APIView):
    authentication_classes = [OperatorStaffAuthentication]
    permission_classes = [IsAdminUser]
    schema = None  # Private operator routes must not enter the public OpenAPI schema.

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        try:
            bucket(request, purpose="operator-desk", limit=240, window=60)
        except SupportRateLimitUnavailable:
            raise OperatorRateLimitUnavailable from None

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response


def page(queryset, request, size=30):
    number = serializers.IntegerField(min_value=1, max_value=1000).run_validation(
        request.query_params.get("page", "1")
    )
    start = (number - 1) * size
    rows = list(queryset[start:start + size + 1])
    return rows[:size], number + 1 if len(rows) > size else None


def choice(request, name, choices):
    value = request.query_params.get(name, "")
    if value and value not in choices:
        raise serializers.ValidationError({name: "Invalid filter."})
    return value


def eligible_operators():
    emails = sorted(settings.HOOKSTRIDE_OPS_OPERATOR_EMAILS)[:100]
    users = get_user_model().objects.annotate(normalized_email=Lower("email")).filter(
        normalized_email__in=emails
    ).order_by("pk")
    groups = {}
    for user in users.iterator():
        groups.setdefault(user.email.casefold(), []).append(user)
    return [
        group[0] for group in groups.values()
        if len(group) == 1 and group[0].is_staff and group[0].is_active
    ]


def ticket_row(ticket, actor=None):
    return {
        "id": str(ticket.pk), "reference": ticket.reference,
        "subject": redact_stored_text(ticket.subject),
        "category": ticket.category, "priority": ticket.priority, "status": ticket.status,
        "account_id": ticket.account_id, "project_id": ticket.project_id,
        "assigned_to": ticket.assigned_to_id, "in_app": ticket.in_app,
        "email_required": ticket.email_required,
        "assigned_to_me": actor is not None and ticket.assigned_to_id == actor.pk,
        "created_at": ticket.created_at, "updated_at": ticket.updated_at,
        "satisfaction": ticket.satisfaction,
        "recovery_state": ticket.recovery_state,
        "recovery_hold_until": ticket.recovery_hold_until,
        "recovery_identity_verified": False,
        "recovery_reset_available": False,
    }


def audit(actor, obj, action):
    # Existing Django admin audit storage; no customer text or payment details.
    LogEntry.objects.create(
        user_id=actor.pk, content_type=ContentType.objects.get_for_model(obj),
        object_id=str(obj.pk), object_repr=f"{obj._meta.model_name} {obj.pk}"[:200],
        action_flag=CHANGE, change_message="ops:" + action,
    )


class TicketsView(StaffOpsView):
    def get(self, request):
        tickets = SupportTicket.objects.order_by("-created_at", "-pk").defer("description")
        for name, values in (("status", SupportTicket.Status.values),
                             ("category", SupportTicket.Category.values),
                             ("priority", SupportTicket.Priority.values)):
            value = choice(request, name, values)
            if value:
                tickets = tickets.filter(**{name: value})
        recovery = choice(
            request, "recovery", {
                "not_started", "awaiting_evidence", "review_required",
                "unverified_hold", "declined", "cancelled",
            }
        )
        if recovery:
            tickets = tickets.filter(
                category__in=("account", "security"),
                recovery_state="" if recovery == "not_started" else recovery,
            )
        assignment = choice(request, "assignment", {"mine", "unassigned"})
        if assignment == "mine":
            tickets = tickets.filter(assigned_to=request.user)
        elif assignment == "unassigned":
            tickets = tickets.filter(assigned_to__isnull=True)
        ref = request.query_params.get("reference", "").strip().upper()
        if ref:
            import re
            if not re.fullmatch(r"HS-[0-9A-F]{12}", ref):
                raise serializers.ValidationError({"reference": "Enter an HS- ticket reference."})
            prefix = ref[3:]
            tickets = tickets.filter(id__range=(uuid.UUID(hex=prefix + "0" * 20),
                                                uuid.UUID(hex=prefix + "f" * 20)))
        rows, next_page = page(tickets, request)
        return Response({"tickets": [ticket_row(t, request.user) for t in rows],
            "next_page": next_page})


class TicketUpdate(serializers.Serializer):
    version = serializers.DateTimeField()
    status = serializers.ChoiceField(choices=SupportTicket.Status.choices, required=False)
    priority = serializers.ChoiceField(choices=SupportTicket.Priority.choices, required=False)
    note = serializers.CharField(max_length=4000, required=False)
    reply = serializers.BooleanField(default=False)
    assignment = serializers.ChoiceField(
        choices=["claim", "release", "transfer"], required=False
    )
    assignee_id = serializers.IntegerField(min_value=1, required=False)
    recovery_state = serializers.ChoiceField(
        choices=[
            "awaiting_evidence", "review_required", "unverified_hold", "declined", "cancelled",
        ],
        required=False
    )
    email_required = serializers.BooleanField(required=False)


def _recovery_hold_eligible(ticket, actor):
    requester = ticket.recovery_evidence_requested_by
    linked_scope = bool(ticket.user_id and (
        not ticket.account_id or AccountMembership.objects.filter(
            user_id=ticket.user_id, account_id=ticket.account_id, is_active=True,
            account__is_active=True,
        ).exists()
    ))
    return bool(
        actor.is_superuser and linked_scope and ticket.recovery_state == "review_required"
        and requester and requester.pk != actor.pk and requester.is_active and requester.is_staff
    )


class TicketView(StaffOpsView):
    def get(self, request, ticket_id):
        ticket = SupportTicket.objects.filter(pk=ticket_id).first()
        if not ticket:
            raise NotFound("Ticket not found.")
        notes = list(ticket.notes.order_by("-created_at", "-pk")[:51])
        messages = (
            list(ticket.conversation.messages.order_by("-created_at", "-pk")[:41])
            if ticket.transcript_shared and ticket.conversation_id else []
        )
        audit(request.user, ticket, "ticket.view")
        return Response({
            **ticket_row(ticket, request.user), "email": ticket.email,
            "description": redact_stored_text(ticket.description),
            "operators": [
                {"id": str(user.pk), "email": user.email} for user in eligible_operators()
            ] if request.user.is_superuser or ticket.assigned_to_id == request.user.pk else [],
            "can_review_recovery": request.user.is_superuser,
            "recovery_hold_eligible": _recovery_hold_eligible(ticket, request.user),
            "notes": [{"content": redact_stored_text(n.content), "public": n.is_public,
                "customer": n.is_customer,
                "created_at": n.created_at}
                      for n in reversed(notes[:50])],
            "notes_truncated": len(notes) > 50,
            "conversation": [{"role": m.role, "content": redact_transcript_message(m),
                              "created_at": m.created_at}
                             for m in reversed(messages[:40])],
            "conversation_truncated": len(messages) > 40,
        })

    def post(self, request, ticket_id):
        form = TicketUpdate(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        note = safe_text(data["note"]) if data.get("note") else ""
        if data["reply"] and not note:
            raise serializers.ValidationError("A customer reply requires a message.")
        with transaction.atomic():
            ticket = lock_staff_ticket(ticket_id)
            if not ticket:
                raise NotFound("Ticket not found.")
            if ticket.updated_at != data["version"]:
                return Response({"detail": "Ticket changed. Reload before saving."}, status=409)
            if conflicting_handover(ticket, data.get("status")):
                return Response({"detail": "Another active ticket handles this chat."}, status=409)
            changes = []
            previous_status = ticket.status
            if "email_required" in data and data["email_required"] != ticket.email_required:
                if not ticket.in_app or not note or not data["reply"]:
                    raise serializers.ValidationError(
                        "Channel changes require a public explanation on an in-app ticket.")
                ticket.email_required = data["email_required"]
                changes.append("email_required")
            assignment = data.get("assignment")
            if ("assignee_id" in data) != (assignment == "transfer"):
                raise serializers.ValidationError("A transfer requires a target operator.")
            if assignment == "transfer":
                if not request.user.is_superuser and ticket.assigned_to_id != request.user.pk:
                    raise PermissionDenied("Only the assigned operator can transfer this ticket.")
                target = next(
                    (user for user in eligible_operators() if user.pk == data["assignee_id"]), None
                )
                if not target or target.pk == ticket.assigned_to_id:
                    raise serializers.ValidationError("Choose a different eligible operator.")
                previous = ticket.assigned_to_id
                ticket.assigned_to = target
                changes.append("assigned_to")
                audit(request.user, ticket, f"ticket.transfer:{previous}:{target.pk}")
            if "recovery_state" in data and data["recovery_state"] != ticket.recovery_state:
                if ticket.category not in ("account", "security") or not note or data["reply"]:
                    raise serializers.ValidationError(
                        "Recovery triage requires an account/security ticket and an internal note."
                    )
                if not request.user.is_superuser and ticket.assigned_to_id != request.user.pk:
                    raise PermissionDenied("Only the assigned operator may record triage.")
                next_state = data["recovery_state"]
                if ticket.recovery_state in ("declined", "cancelled"):
                    raise serializers.ValidationError(
                        "Open a new recovery request for a closed case."
                    )
                if (next_state not in ("awaiting_evidence", "cancelled")
                        and not request.user.is_superuser):
                    raise PermissionDenied("Recovery decisions require a supervisor.")
                if next_state == "awaiting_evidence":
                    if ticket.recovery_state == "unverified_hold":
                        raise serializers.ValidationError("Cancel or decline the existing hold.")
                    if ticket.recovery_evidence_requested_by_id is None:
                        ticket.recovery_evidence_requested_by = request.user
                        changes.append("recovery_evidence_requested_by")
                if next_state == "review_required" and ticket.recovery_state not in (
                    "awaiting_evidence", "review_required",
                ):
                    raise serializers.ValidationError("Record independent evidence request first.")
                if next_state == "unverified_hold":
                    # A second supervisor may record a non-authorizing review hold.
                    # No proof authority exists, so time alone never approves recovery.
                    if not _recovery_hold_eligible(ticket, request.user):
                        raise PermissionDenied(
                            "A linked account and distinct evidence requester are required."
                        )
                    ticket.recovery_hold_by = request.user
                    ticket.recovery_hold_until = timezone.now() + timedelta(hours=72)
                    changes.extend(["recovery_hold_by", "recovery_hold_until"])
                if next_state in ("unverified_hold", "cancelled") and (
                    assignment not in (None, "keep") or "email_required" in changes
                    or data.get("status", ticket.status) != ticket.status
                    or data.get("priority", ticket.priority) != ticket.priority
                ):
                    raise serializers.ValidationError(
                        "Record recovery hold or cancellation separately from ticket changes."
                    )
                ticket.recovery_state = next_state
                changes.append("recovery_state")
                audit(request.user, ticket, "recovery.triage:" + ticket.recovery_state)
            # Check the currently locked ticket rather than the caller's last
            # queue snapshot. A combined claim+reply is valid only when this
            # actor can actually win that claim; release/transfer cannot reply.
            if is_automatic_handoff(ticket) and data["reply"] and (
                assignment in ("release", "transfer")
                or (ticket.assigned_to_id != request.user.pk and not (
                    assignment == "claim" and ticket.assigned_to_id is None
                ))
            ):
                raise PermissionDenied("Claim this support ticket before replying.")
            if assignment == "claim" and ticket.assigned_to_id not in (None, request.user.pk):
                return Response({"detail": "Ticket is already assigned."}, status=409)
            if assignment == "release" and ticket.assigned_to_id != request.user.pk:
                return Response({
                    "detail": "Only the assigned operator can release this ticket."}, status=409)
            if assignment in ("claim", "release") and (
                assignment == "release" or ticket.assigned_to_id is None
            ):
                ticket.assigned_to = request.user if assignment == "claim" else None
                changes.append("assigned_to")
            for field in ("status", "priority"):
                if field in data and getattr(ticket, field) != data[field]:
                    setattr(ticket, field, data[field])
                    changes.append(field)
            if (
                "status" in changes
                and ticket.status in (SupportTicket.Status.OPEN, SupportTicket.Status.IN_PROGRESS)
                and ticket.satisfaction is not None
            ):
                ticket.satisfaction = None
                changes.append("satisfaction")
            if "status" in changes:
                terminal = ticket.status in (
                    SupportTicket.Status.RESOLVED, SupportTicket.Status.CLOSED,
                )
                if terminal and previous_status not in (
                    SupportTicket.Status.RESOLVED, SupportTicket.Status.CLOSED,
                ):
                    ticket.resolution_at = timezone.now()
                    changes.append("resolution_at")
                elif not terminal and ticket.resolution_at is not None:
                    ticket.resolution_at = None
                    changes.append("resolution_at")
                new_notification(ticket, "status", ticket.email,
                    "Hookstride support " + ticket.reference,
                                 "Your support ticket " + ticket.reference + " is now "
                                 + ticket.get_status_display() + ".")
            if note:
                SupportTicketNote.objects.create(ticket=ticket, author=request.user,
                                                 content=note, is_public=data["reply"])
                if data["reply"]:
                    new_notification(ticket, "reply", ticket.email,
                        "Hookstride support reply " + ticket.reference,
                                     reply_notification_body(ticket, note))
            if changes or note:
                ticket.save(update_fields=[*changes, "updated_at"])
                audit(request.user, ticket, "ticket.update:" + ",".join(changes + (
                    ["reply" if data["reply"] else "note"] if note else [])))
                transaction.on_commit(enqueue_notifications)
            return Response(ticket_row(ticket, request.user))


def workspace_row(account):
    return {"id": str(account.pk), "name": account.name, "slug": account.slug,
            "active": account.is_active, "created_at": account.created_at}


class CustomersView(StaffOpsView):
    def get(self, request):
        query = request.query_params.get("q", "").strip()
        accounts = Account.objects.order_by("-created_at", "-pk")
        if query:
            if len(query) > 254:
                raise serializers.ValidationError("Search is too long.")
            try:
                identity = uuid.UUID(query)
            except ValueError:
                identity = None
            if identity:
                accounts = accounts.filter(pk=identity)
            elif "@" in query:
                email = serializers.EmailField().run_validation(query)
                member_accounts = AccountMembership.objects.filter(
                    user__email__iexact=email
                ).values("account_id")
                accounts = accounts.filter(pk__in=member_accounts)
            else:
                accounts = accounts.filter(Q(slug__iexact=query) | Q(name__iexact=query))
        rows, next_page = page(accounts, request)
        return Response({"customers": [workspace_row(a) for a in rows], "next_page": next_page})


class CustomerView(StaffOpsView):
    def get(self, request, account_id):
        account = Account.objects.filter(pk=account_id).first()
        if not account:
            raise NotFound("Workspace not found.")
        projects = list(Project.objects.filter(account=account).order_by("-created_at", "-pk")[:51])
        members = list(AccountMembership.objects.filter(account=account).order_by("pk")
                       .values("user__email", "role")[:51])
        tickets = list(SupportTicket.objects.filter(account=account).order_by("-created_at", "-pk")
                       .defer("description")[:21])
        audit(request.user, account, "workspace.view")
        return Response({
            **workspace_row(account),
            "projects": [
                {"id": str(p.pk), "name": p.name, "active": p.is_active} for p in projects[:50]
            ],
            "projects_truncated": len(projects) > 50,
            "members": members[:50], "members_truncated": len(members) > 50,
            "tickets": [ticket_row(t, request.user) for t in tickets[:20]],
            "tickets_truncated": len(tickets) > 20,
        })


class ProjectView(StaffOpsView):
    def get(self, request, project_id):
        project = Project.objects.filter(pk=project_id).first()
        if not project:
            raise NotFound("Project not found.")
        subscription = ProjectSubscription.objects.filter(project=project).values(
            "plan_code", "status", "provider", "current_period_end"
        ).first()
        charges = list(BillingRecord.objects.filter(subscription__project=project)
                       .order_by("-occurred_at", "-pk").values(
                           "id", "status", "amount_minor", "currency", "plan_code",
                           "occurred_at")[:20])
        refunds = list(BillingRefund.objects.filter(billing_record__subscription__project=project)
                       .order_by("-updated_at", "-pk").values(
                           "id", "billing_record_id", "status", "amount_minor", "currency",
                           "requires_review", "updated_at")[:20])
        reader = go_diagnostics.reader_for(project)
        events = list(Event.objects.filter(endpoint__project=project)
                      .order_by("-created_at", "-pk").values(
                          "id", "status", "attempt_count", "created_at", "next_attempt_at")[:20])
        if reader is not None:
            events = go_diagnostics.recent(reader, project)
        audit(request.user, project, "project.view")
        return Response({"id": str(project.pk), "account_id": str(project.account_id),
                         "name": project.name, "active": project.is_active,
                         "subscription": subscription, "charges": charges, "refunds": refunds,
                         "events": events, "data_source": "go" if reader else "django"})


class EventView(StaffOpsView):
    def get(self, request, project_id, event_id):
        project = Project.objects.filter(pk=project_id).first()
        if not project:
            raise NotFound("Project not found.")
        reader = go_diagnostics.reader_for(project)
        if reader is not None:
            data = go_diagnostics.detail(reader, project, event_id)
            audit(request.user, project, f"delivery.go.view:{event_id}")
            return Response(data)
        event = Event.objects.filter(pk=event_id, endpoint__project_id=project_id).only(
            "id", "status", "attempt_count", "created_at", "next_attempt_at").first()
        if not event:
            raise NotFound("Delivery not found in this project.")
        attempts = DeliveryAttempt.objects.filter(event=event).order_by("-attempt_number").values(
            "attempt_number", "status_code", "duration_ms", "error", "created_at")[:30]
        audit(request.user, event, "delivery.view")
        return Response({"id": str(event.pk), "status": event.status, "data_source": "django",
            "attempt_count": event.attempt_count,
                         "created_at": event.created_at, "next_attempt_at": event.next_attempt_at,
                         "attempts": [{**{k: v for k, v in a.items() if k != "error"},
                                       "reason": classify_delivery_attempt(
                                           a["status_code"], a["error"]
                                       )}
                                      for a in attempts]})


class AuditView(StaffOpsView):
    def get(self, request):
        rows, next_page = page(LogEntry.objects.filter(change_message__startswith="ops:")
                               .order_by("-action_time", "-pk").values(
                                   "action_time", "user_id", "object_id", "change_message"),
                                   request)
        return Response({"entries": rows, "next_page": next_page})
