"""Tenant-safe support API: public docs, scoped diagnostics and staff tickets."""

import json
import logging
import re
import uuid
from datetime import UTC, timedelta

import httpx
from django.conf import settings
from django.core import signing
from django.core.cache import cache
from django.db import transaction
from django.db.models import F
from django.http import StreamingHttpResponse
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied, Throttled
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.controlplane.access import get_project_membership
from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.events import go_history
from apps.security.passwordless import digest
from apps.webhooks.log_redaction import CREDENTIAL_PATTERN
from apps.webhooks.models import DeliveryAttempt, Event

from .ai import provider_failure_category, stream_answer
from .conversation_assistance import (
    conversation_project_scope,
    dashboard_guidance,
    is_summary_request,
    normalize_project_scope,
    project_context,
    readable_lookup_scope,
    readable_project_scope,
    record_project_scope,
    verified_identifier_reply,
    verified_reply,
)
from .diagnostics import (
    DIAGNOSTICS_EVENT_ID_REPLY,
    DIAGNOSTICS_UNAVAILABLE_REPLY,
    classify_delivery_attempt,
    diagnostic_intent_text,
    diagnostic_summary,
    infer_diagnostic_project,
    is_diagnostics_question,
    needs_specific_event_id,
    requested_event_id,
)
from .followups import contextual_answer, followup_kind
from .intents import (
    canned_answer,
    direct_support_answer,
    held_receipt_answer,
    requests_human_support,
    usage_policy_answer,
)
from .knowledge import (
    PROVIDERS,
    STORE,
    direct_reviewed_reply,
    outage_reviewed_reply,
    retrieve,
)
from .lifecycle import conflicting_handover, is_automatic_handoff, lock_staff_ticket
from .models import (
    SupportConversation,
    SupportHandoffReceipt,
    SupportMessage,
    SupportTicket,
    SupportTicketNote,
)
from .policy import (
    AUTH_HEADER_CREDENTIAL_RE,
    PRIVATE_REPLY,
    UNVERIFIED_REPLY,
    approved_references,
    is_private_question,
    is_safe_answer,
    is_safe_generated_answer,
    normalize,
)
from .public_guidance import resolve_public_guide, resolve_status_guidance
from .release_pricing import (
    is_credit_terms_balance_query,
    pricing_request_summary,
    release_price_answer,
)
from .tasks import enqueue_notifications, new_notification, reply_notification_body

logger = logging.getLogger(__name__)
SALT = "hookstride-support-conversation-v1"
SECRET_RE = re.compile(
    r"(?i)(?:whr(?:k|ctl|r|sec|sam)_[a-z0-9_-]{12,}|"
    r"whsec_[a-z0-9]{12,}|sk_(?:test|live)_[a-z0-9]{8,}|"
    r"sk-(?:proj-)?[a-z0-9_-]{15,}|gh[pousr]_[a-z0-9_]{15,}|"
    r"github_pat_[a-z0-9_]{15,}|xox[baprs]-[a-z0-9-]{15,}|"
    r"re_[a-z0-9]{20,}|AIza[a-z0-9_-]{20,}|AKIA[A-Z0-9]{16}|"
    r"(?:authorization\s*:\s*)?bearer\s+[^\s]{12,}|"
    r"(?<![a-z0-9_])[\x22\x27]?(?:otp|password|passphrase|"
    r"recovery[_ -]?codes?|secret|token|key|"
    r"(?:api|client|signing|webhook|access|refresh|control|session|"
    r"auth|private|origin)[_ -]?(?:secret|key|token))"
    r"[\x22\x27]?\s*[:=]\s*[\x22\x27]?[^\s\x22\x27,;}\]]{6,})"
)


# Read-time defense for historical records, including formats that predate
# support input validation. Normalize only for detection; never echo a match.
_LEGACY_CREDENTIAL_RE = re.compile(
    r"(?i)(?:-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|"
    r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|"
    r"\b(?:https?|postgres(?:ql)?|redis|amqp)://[^\s/@]+:[^\s/@]+@|"
    r"(?<![a-z0-9_])[\"']?(?:otp|password|passwd|passphrase|pin|"
    r"recovery[_ -]?codes?|secret|token|(?:api|client|signing|webhook|access|"
    r"refresh|control|session|auth|private|origin)[_ -]?(?:secret|key|token))"
    r"[\"']?\s*[:=]\s*[\"']?[^\s\"',;}]+)"
)


def stored_text_has_credentials(value):
    if not isinstance(value, str):
        return True
    # Decode several nested layers, including formatting controls inserted
    # into percent escapes. Bound the work and fail closed on deeper nesting.
    for _ in range(4):
        if any(rule.search(value) for rule in (SECRET_RE, CREDENTIAL_PATTERN,
                                               _LEGACY_CREDENTIAL_RE, AUTH_HEADER_CREDENTIAL_RE)):
            return True
        normalized = normalize(value)
        if normalized == value:
            return False
        value = normalized
    return True


def redact_stored_text(value):
    """Return safe historical prose or omit the entire credential-bearing field."""
    return "[Redacted: credential material]" if stored_text_has_credentials(value) else value


def redact_transcript_message(message):
    if stored_text_has_credentials(message.content):
        return "[Redacted: credential material]"
    if message.role == SupportMessage.Role.ASSISTANT and not is_safe_answer(message.content):
        return PRIVATE_REPLY
    return message.content


def safe_text(value):
    if stored_text_has_credentials(value):
        raise serializers.ValidationError(
            "Please remove credentials, verification codes and other secrets."
        )
    return value.strip()


class SupportRateLimitUnavailable(PermissionDenied):
    """Distinguish infrastructure failure while preserving legacy support responses."""

    default_detail = "Support is temporarily unavailable."


def support_tier(project):
    from apps.billing.plan_policy import SUPPORT_TIERS
    from apps.billing.workspace_entitlements import commercial_plan

    return SUPPORT_TIERS[commercial_plan(project.account_id) if project else "free"]


def priority_support(project):
    return support_tier(project) == "priority"


def bucket(request, *, purpose, limit, window=3600):
    """Atomic shared-cache throttle; fail closed when cache is unavailable."""
    user = request.user
    principal = str(user.pk) if user.is_authenticated else request.META.get("REMOTE_ADDR", "")
    key = "support:" + purpose + ":" + digest(principal)
    try:
        if cache.add(key, 1, timeout=window):
            return
        if cache.incr(key) <= limit:
            return
    except Exception:
        logger.warning("Support rate-limit cache unavailable")
        raise SupportRateLimitUnavailable from None
    raise Throttled(detail="Support limit reached. Please try later.")


def resolve_project(request, project_id):
    if not project_id:
        return None
    if not request.user.is_authenticated:
        raise PermissionDenied("Sign in to view project details.")
    project, _ = get_project_membership(request.user, project_id)
    return project


def conversation_token(conversation):
    return signing.dumps({"id": str(conversation.pk)}, salt=SALT, compress=True)


def _signed_conversation_id(request, token):
    try:
        data = signing.loads(
            token, salt=SALT,
            max_age=30 * 24 * 3600 if request.user.is_authenticated else 24 * 3600,
        )
        return uuid.UUID(data["id"])
    except (signing.BadSignature, KeyError, ValueError, TypeError):
        raise PermissionDenied("Conversation expired or unavailable.") from None


def get_conversation(request, token, *, project=None):
    try:
        conv = SupportConversation.objects.get(pk=_signed_conversation_id(request, token))
    except SupportConversation.DoesNotExist:
        raise PermissionDenied("Conversation expired or unavailable.") from None
    requested_user = request.user.pk if request.user.is_authenticated else None
    if conv.user_id != requested_user or not readable_lookup_scope(request.user, conv):
        raise PermissionDenied("Conversation unavailable.")
    # Never attach a previous public or different-project conversation to a project.
    if project is not None and conv.project_id != project.pk:
        raise PermissionDenied("This conversation belongs to another project.")
    if conv.project_id and project is None:
        # Explicit project authorization must be repeated on every request.
        resolve_project(request, conv.project_id)
    return conv


def status_for_project(project, event_id=None):
    if go_history.uses_go_history(project):
        return go_history.support_delivery_evidence(project, event_id)
    events = Event.objects.filter(endpoint__project=project)
    if event_id:
        events = events.filter(id=event_id)
    event = events.order_by("-created_at").values(
        "id", "event_type", "status", "attempt_count", "created_at"
    ).first()
    # Only status fields, never user-controlled messages, raw logs or payloads.
    data = {"recent_event": None}
    if event:
        attempt = (
            DeliveryAttempt.objects.filter(event_id=event["id"])
            .order_by("-attempt_number")
            .values("status_code", "duration_ms", "created_at", "error")
            .first()
        )
        data["recent_event"] = {
            "id": str(event["id"]),
            "status": event["status"],
            "attempts": event["attempt_count"],
            "created_at": event["created_at"].isoformat(),
            "last_http_status": attempt["status_code"] if attempt else None,
            "last_duration_ms": attempt["duration_ms"] if attempt else None,
        }
        if attempt:
            code = attempt["status_code"]
            data["last_attempt"] = {
                "http_status": code if isinstance(code, int) and 100 <= code <= 599 else None,
                "reason": classify_delivery_attempt(code, attempt["error"]),
            }
    return data


def sse(name, data):
    # JSON unicode escapes preserve the decoded value without emitting literal
    # HTML delimiters; the event stream is data, never a markup response.
    payload = json.dumps(data).translate({
        ord("<"): r"\u003c", ord(">"): r"\u003e", ord("&"): r"\u0026",
    })
    return "event: " + name + "\ndata: " + payload + "\n\n"


class ChatInput(serializers.Serializer):
    guidance_only = serializers.BooleanField(default=False)
    dashboard_section = serializers.ChoiceField(required=False, choices=[
        "Delivery Inspector", "Destinations", "Inbound Sources", "Test Webhook Studio",
        "Overview", "Projects", "Workspace & Team", "Billing & Quota", "Account Settings",
        "API Keys & Security", "Alerts & Issues", "Routing & Transforms", "DLQ & Auto-Replay",
        "Customer Portal",
    ])
    message = serializers.CharField(min_length=1, max_length=1200)
    conversation = serializers.CharField(required=False, max_length=500)
    project_id = serializers.UUIDField(required=False)
    event_id = serializers.UUIDField(required=False)
    handoff_request_id = serializers.UUIDField(required=False)
    handoff_topic = serializers.ChoiceField(
        choices=("billing", "account", "integration", "other"), required=False,
    )

    def validate(self, data):
        if "handoff_topic" in data and "handoff_request_id" not in data:
            raise serializers.ValidationError("A handoff topic requires an explicit request.")
        return data

    def validate_message(self, value):
        return safe_text(value)


class ConversationDeleteInput(serializers.Serializer):
    conversation = serializers.CharField(required=False, max_length=500)
    clear_history = serializers.BooleanField(default=False)
    project_id = serializers.UUIDField(required=False)

    def validate(self, data):
        if bool(data.get("conversation")) == data["clear_history"]:
            raise serializers.ValidationError("Choose a conversation or clear this history.")
        return data


_ACTIVE_TICKET = [SupportTicket.Status.OPEN, SupportTicket.Status.IN_PROGRESS]
_EVENT_STATES = {"pending", "delivering", "delivered", "failed",
                 "held_for_credits", "expired_for_credits"}


def chat_stream(items):
    response = StreamingHttpResponse(items, content_type="text/event-stream")
    response["Cache-Control"] = "no-store, no-transform"
    response["X-Accel-Buffering"] = "no"
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    return response


def _handoff_context(project, event_id, *, topic="other", price_summary=None):
    # Use only scoped, verified IDs/enums/timestamps, never a model-generated
    # summary, labels from submitted text, or receiver details.
    lines = ["The customer explicitly requested a human in Support chat."]
    if topic != "other":
        lines.append(f"Topic: {topic}.")
    if price_summary:
        lines.append(price_summary)
    if project is None:
        return "\n".join(lines)
    lines.append(f"Project reference: {project.pk}")
    if not event_id:
        return "\n".join(lines)
    if go_history.uses_go_history(project):
        try:
            evidence = go_history.support_delivery_evidence(project, event_id)
        except go_history.GoHistoryUnavailable:
            return "\n".join(lines)
        recent = evidence.get("recent_event")
        event_status = recent.get("status") if isinstance(recent, dict) else None
        if isinstance(event_status, str) and event_status in _EVENT_STATES:
            lines.extend((f"Event reference: {event_id}", f"Status at handoff: {event_status}"))
        return "\n".join(lines)
    event = Event.objects.filter(pk=event_id, endpoint__project=project).values(
        "endpoint_id", "status", "created_at",
    ).first()
    if event and event["status"] in _EVENT_STATES:
        lines.extend((
            f"Event reference: {event_id}",
            f"Destination reference: {event['endpoint_id']}",
            f"Status at handoff: {event['status']}",
            "Event created (UTC): " + event["created_at"].astimezone(UTC).isoformat(),
        ))
    return "\n".join(lines)


def _visible_active_ticket(user, conv):
    from .human import ticket_scope_is_readable

    ticket = SupportTicket.objects.filter(
        user=user, conversation=conv, in_app=True, status__in=_ACTIVE_TICKET,
    ).order_by("-created_at").first()
    if ticket is not None and not ticket_scope_is_readable(user, ticket):
        raise PermissionDenied("Conversation unavailable.")
    return ticket


def _handoff_conflict(ticket):
    return Response(
        {"detail": "Human support is handling this conversation. Open your support tickets.",
         "human_ticket_id": str(ticket.pk)},
        status=409, headers={"Cache-Control": "private, no-store"},
    )


def _human_handoff(request, data):
    if not request.user.is_authenticated:
        return Response(
            {"detail": "Sign in to request human support in chat, "
                       "or use the support contact form."},
            status=403, headers={"Cache-Control": "private, no-store"},
        )
    bucket(request, purpose="human-handoff", limit=8)
    user = request.user
    project = resolve_project(request, data.get("project_id"))
    project_id = project.pk if project else None
    account_id = project.account_id if project else None
    signed = data.get("conversation")
    signed_id = _signed_conversation_id(request, signed) if signed else None
    request_id = data["handoff_request_id"]
    # Receipt first, followed by conversation/ticket. A retry must not bind
    # the same request ID to a different thread, even after transcript erasure.
    from .human import owned_tickets, ticket_scope_is_readable

    with transaction.atomic():
        receipt, _ = SupportHandoffReceipt.objects.get_or_create(
            user=user, request_id=request_id, defaults={"requested_conversation_id": signed_id},
        )
        receipt = SupportHandoffReceipt.objects.select_for_update().get(pk=receipt.pk)
        if receipt.requested_conversation_id != signed_id:
            raise PermissionDenied("Conversation unavailable.")
        if receipt.ticket_id:
            ticket = owned_tickets(user).select_related("conversation").filter(
                pk=receipt.ticket_id, project_id=project_id, account_id=account_id,
            ).first()
            if not ticket or not ticket_scope_is_readable(user, ticket):
                raise PermissionDenied("Conversation unavailable.")
            conv = ticket.conversation
        else:
            if signed_id:
                conv = SupportConversation.objects.select_for_update().filter(
                    pk=signed_id, user=user,
                ).first()
                if (not conv or conv.project_id != project_id or conv.account_id != account_id
                        or not readable_lookup_scope(user, conv)):
                    raise PermissionDenied("Conversation unavailable.")
            else:
                if project_id and not readable_project_scope(user, [str(project_id)]):
                    raise PermissionDenied("Conversation unavailable.")
                conv = SupportConversation.objects.create(
                    user=user, account_id=account_id, project_id=project_id,
                )
            ticket = _visible_active_ticket(user, conv)
            if ticket is None:
                email = user.email or user.username
                if not email:
                    raise PermissionDenied("Support cannot verify the signed-in account.")
                # Topic is triage metadata only, never an authorization boundary.
                # Only an already-scoped conversation may provide typed quote context.
                previous = conv.messages.filter(role=SupportMessage.Role.USER).order_by(
                    "-created_at"
                ).values_list("content", flat=True).first() or ""
                price_summary = (
                    pricing_request_summary(previous) if not is_private_question(previous) else None
                )
                topic = data.get("handoff_topic", "other")
                if topic == "other":
                    if price_summary or re.search(
                        r"\b(?:billing|pricing|payment)\b", data["message"], re.I
                    ):
                        topic = "billing"
                    elif re.search(r"\b(?:my account|account access)\b", data["message"], re.I):
                        topic = "account"
                    elif re.search(r"\b(?:delivery|webhooks?)\b", data["message"], re.I):
                        topic = "integration"
                categories = {
                    "billing": SupportTicket.Category.BILLING,
                    "account": SupportTicket.Category.ACCOUNT,
                    "integration": SupportTicket.Category.TECHNICAL,
                    "other": SupportTicket.Category.OTHER,
                }
                ticket = SupportTicket.objects.create(
                    user=user, account_id=account_id, project_id=project_id, conversation=conv,
                    attached_project_ids=conversation_project_scope(conv),
                    in_app=True, transcript_shared=False, email=email,
                    priority=(SupportTicket.Priority.HIGH if priority_support(project)
                              else SupportTicket.Priority.NORMAL),
                    category=categories[topic], subject="Human support requested",
                    description=_handoff_context(
                        project, data.get("event_id"), topic=topic, price_summary=price_summary,
                    ),
                )
            receipt.ticket = ticket
            receipt.save(update_fields=["ticket"])
    # Acknowledgment follows commit. Do not claim a person is present or
    # guarantee a response time. No email or AI callback for this channel.
    payload = {"kind": "human_handoff", "ticket_id": str(ticket.pk),
               "reference": ticket.reference, "status": ticket.status,
               "assigned": ticket.assigned_to_id is not None}
    message = (
        "Your request is in the support queue."
        if ticket.status in _ACTIVE_TICKET and not payload["assigned"]
        else "Open your support ticket to continue."
    )
    return chat_stream(iter((
        sse("start", {
            "conversation": conversation_token(conv) if conv else None, "references": [],
        }),
        sse("action", payload),
        sse("delta", {"text": message}),
        sse("done", {"id": str(ticket.pk)}),
    )))


class SupportChatView(APIView):
    authentication_classes = [ControlPlaneTokenAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def get(self, request):
        token = request.query_params.get("conversation", "")
        if request.query_params.get("history") == "1":
            if not request.user.is_authenticated:
                return Response({"conversations": []}, headers={"Cache-Control": "no-store"})
            raw_project = request.query_params.get("project_id", "")
            if raw_project:
                try:
                    selected_project = resolve_project(request, uuid.UUID(raw_project))
                except (ValueError, TypeError):
                    raise serializers.ValidationError(
                        {"project_id": "Invalid project ID."}
                    ) from None
            else:
                selected_project = None
            conversations = (
                SupportConversation.objects.filter(
                    user=request.user, project=selected_project,
                    updated_at__gte=timezone.now()
                    - timedelta(days=settings.SUPPORT_CONVERSATION_RETENTION_DAYS),
                )
                .order_by("-updated_at")[:20]
            )
            result = []
            for item in conversations:
                if not readable_lookup_scope(request.user, item):
                    continue
                first = item.messages.filter(role=SupportMessage.Role.USER).order_by(
                    "created_at"
                ).values_list("content", flat=True).first() or ""
                title = (
                    "Support conversation" if stored_text_has_credentials(first)
                    else first.strip()[:90]
                )
                result.append({
                    "conversation": conversation_token(item),
                    "id": str(item.pk),
                    "title": title or "Support conversation",
                    "updated_at": item.updated_at.isoformat(),
                })
            response = Response({"conversations": result})
            response["Cache-Control"] = "private, no-store"
            return response
        if len(token) > 500:
            return Response({"messages": []})
        if not token and request.user.is_authenticated:
            raw_project = request.query_params.get("project_id", "")
            if raw_project:
                try:
                    selected_id = uuid.UUID(raw_project)
                except (ValueError, TypeError):
                    raise serializers.ValidationError(
                        {"project_id": "Invalid project ID."}
                    ) from None
                selected_project = resolve_project(request, selected_id)
            else:
                selected_project = None
            recent = SupportConversation.objects.filter(
                user=request.user, project=selected_project,
                updated_at__gte=timezone.now() - timedelta(days=30),
            ).order_by("-updated_at")[:20]
            latest = next((
                item for item in recent if readable_lookup_scope(request.user, item)
            ), None)
            if latest:
                token = conversation_token(latest)
        if not token:
            return Response({"messages": []})
        conv = get_conversation(request, token)
        if request.query_params.get("project_id") and (
            str(conv.project_id) != request.query_params["project_id"]
        ):
            raise PermissionDenied("Select the original project to open this conversation.")
        history = []
        for message in conv.messages.order_by("created_at")[:40]:
            # Old conversations may contain unsafe answers produced before the
            # public-knowledge fix; never replay those details to the browser.
            content = redact_transcript_message(message)
            unsafe = content != message.content
            history.append({
                "id": str(message.pk),
                "role": message.role,
                "content": content,
                "references": [] if unsafe else approved_references(message.references),
                "feedback": message.feedback,
            })
        active_ticket = None
        if request.user.is_authenticated:
            active_ticket = _visible_active_ticket(request.user, conv)
        response = Response({"messages": history, "conversation": token, "id": str(conv.pk),
                             "project_id": str(conv.project_id) if conv.project_id else None,
                             "human_ticket_id": str(active_ticket.pk) if active_ticket else None})
        response["Cache-Control"] = "no-store"
        return response

    @extend_schema(request=ConversationDeleteInput, responses=OpenApiTypes.OBJECT)
    def delete(self, request):
        form = ConversationDeleteInput(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        project = resolve_project(request, data.get("project_id"))
        bucket(request, purpose="history-delete", limit=120)
        with transaction.atomic():
            if data["clear_history"]:
                if not request.user.is_authenticated:
                    raise PermissionDenied("Sign in to clear saved conversation history.")
                # History is private to the caller and the selected project.
                # No project selected means only their unscoped conversations.
                conversations = SupportConversation.objects.filter(
                    user=request.user, project=project
                )
            else:
                conversation = get_conversation(
                    request, data["conversation"], project=project
                )
                conversations = SupportConversation.objects.filter(pk=conversation.pk)
            # Keep the ticket's authorization boundary after the customer erases
            # their AI transcript. Never turn revoked provenance into public scope.
            # Lock conversations first, in a stable order, matching attach/reopen.
            for attached in conversations.order_by("pk").select_for_update().iterator():
                tickets = list(SupportTicket.objects.select_for_update().filter(
                    conversation=attached, in_app=True
                ).order_by("pk"))
                if not tickets:
                    continue
                recorded = conversation_project_scope(attached)
                for ticket in tickets:
                    prior = normalize_project_scope(ticket.attached_project_ids)
                    merged = (
                        normalize_project_scope(sorted(set(prior) | set(recorded)))
                        if prior is not None and recorded is not None else None
                    )
                    ticket.attached_project_ids = merged
                    ticket.save(update_fields=["attached_project_ids"])
            _, deleted = conversations.delete()
        return Response(
            {"deleted": deleted.get(SupportConversation._meta.label, 0)},
            headers={"Cache-Control": "private, no-store"},
        )

    @extend_schema(request=ChatInput, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        form = ChatInput(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        guidance = data["guidance_only"]
        if guidance and (not request.user.is_authenticated or data.get("handoff_request_id")):
            raise PermissionDenied("Dashboard guidance requires a signed-in, read-only chat.")
        explicit_human = requests_human_support(data["message"])
        # A retry key is also a protocol opt-in: legacy widget builds cannot
        # consume human_handoff SSE and must not accidentally file a ticket.
        if explicit_human and data.get("handoff_request_id"):
            return _human_handoff(request, data)
        # Public requests share a trusted backend egress IP behind a Worker.
        # The global ceiling stays finite; per-conversation caps limit individuals.
        project = resolve_project(request, data.get("project_id"))
        from apps.billing.plan_policy import CHAT_HOURLY_LIMITS

        limit = CHAT_HOURLY_LIMITS[support_tier(project)]
        bucket(request, purpose="chat", limit=limit if request.user.is_authenticated else 120)
        token = data.get("conversation")
        if token:
            conv = get_conversation(request, token, project=project)
            if conv.project_id and project is None:
                raise PermissionDenied("Select the conversation\x27s project to continue.")
            if request.user.is_authenticated:
                ticket = _visible_active_ticket(request.user, conv)
                if ticket:
                    return _handoff_conflict(ticket)
            limit = 40 if request.user.is_authenticated else 24
            if conv.messages.count() >= limit:
                return Response(
                    {"detail": "Start a new support conversation."},
                    status=status.HTTP_429_TOO_MANY_REQUESTS,
                )
        else:
            conv = SupportConversation.objects.create(
                user=request.user if request.user.is_authenticated else None,
                project=project,
                account=project.account if project else None,
            )
            token = conversation_token(conv)
        question = data["message"]
        blocked = is_private_question(question)
        summary_mode = not blocked and is_summary_request(question)
        scoped_event_request = bool(
            (data.get("event_id") or requested_event_id(question))
            and is_diagnostics_question(question)
        )
        direct = (
            (direct_support_answer(question, safety_only=True)
             or (None if scoped_event_request else resolve_status_guidance(question)))
            if not blocked and not summary_mode and not explicit_human else None
        )
        followup = None if blocked or summary_mode or direct else followup_kind(question)
        prior_user_questions = list(
            conv.messages.filter(role=SupportMessage.Role.USER)
            .order_by("-created_at").values_list("content", flat=True)[:4]
        )
        earlier_user = prior_user_questions[0] if prior_user_questions else ""
        earlier_answer = (
            conv.messages.filter(role=SupportMessage.Role.ASSISTANT)
            .order_by("-created_at").values_list("content", flat=True).first() or ""
        )
        held_policy = (
            held_receipt_answer(question, earlier_user)
            if not blocked and not summary_mode and not explicit_human and not direct
            and not scoped_event_request else None
        )
        if (not direct and not held_policy and not blocked and not summary_mode
                and not explicit_human and not scoped_event_request):
            direct = direct_support_answer(question)
            if direct:
                followup = None
        price_answer = (
            release_price_answer(
                question, earlier_user, prior_questions=list(reversed(prior_user_questions)),
            )
            if not blocked and not summary_mode and not explicit_human and not direct
            and not scoped_event_request else None
        )
        if price_answer and held_policy:
            price_answer += "\n\n" + held_policy
        policy_answer = held_policy or (
            usage_policy_answer(question, earlier_user)
            if not blocked and not summary_mode and not price_answer and not direct
            and not scoped_event_request else None
        )
        # Canonical credit/held/pricing rules and explicit status evidence
        # take precedence over a broad public topic such as SDK or routing.
        if not direct and not blocked and not summary_mode and not explicit_human and not (
            price_answer or policy_answer or scoped_event_request
        ):
            direct = resolve_public_guide(
                question, list(reversed(prior_user_questions)), allow_ambiguous=True,
            )
            if direct:
                followup = None
        from apps.support.billing_context import is_current_billing_query, verified_read_reply
        rollover_balance = is_credit_terms_balance_query(question, price_answer)
        billing_read = (
            verified_read_reply(diagnostic_intent_text(question), project, request.user)
            if (
                not blocked and not summary_mode and not followup
                and (not price_answer or rollover_balance)
                and not direct and request.user.is_authenticated
                and (not policy_answer or is_current_billing_query(question))
            ) else None
        )
        if rollover_balance:
            if billing_read:
                billing_read = (billing_read[0] + "\n\n" + price_answer, billing_read[1])
            else:
                price_answer = (
                    "I cannot verify your current workspace balance from this chat context. "
                    "Sign in and select an authorized project to check it.\n\n" + price_answer
                )
        intent = billing_read or (
            verified_identifier_reply(
                question, earlier_user, project, request.user, earlier_answer, conv
            )
            or verified_reply(
                diagnostic_intent_text(question), earlier_user, project, user=request.user
            )
            if not blocked and not policy_answer and not price_answer and not summary_mode
            and not followup and not direct else None
        )
        if guidance and not blocked and not summary_mode and not scoped_event_request:
            from .dashboard_context import CHOOSE_EVENT, dashboard_reply

            def needs_context(answer):
                return answer in (CHOOSE_EVENT, UNVERIFIED_REPLY) or answer.startswith(
                    "I couldn't finish a tailored answer."
                )

            if needs_context(earlier_answer):
                # Recover the last substantive answer across consecutive failed turns.
                answers = conv.messages.filter(role=SupportMessage.Role.ASSISTANT)
                earlier_answer = next((
                    value for value in answers.order_by("-created_at")
                    .values_list("content", flat=True)[1:4]
                    if not needs_context(value)
                ), "")
            reply = dashboard_reply(
                "open support" if explicit_human else question, prior_user_questions,
                project, request.user, data.get("dashboard_section"), earlier_answer,
            )
            if reply:
                intent = (reply, None)
                direct = followup = price_answer = policy_answer = None
                explicit_human = False
            elif not price_answer and not policy_answer and (
                (intent and intent[1]) or followup or (
                    prior_user_questions and re.fullmatch(
                        r"(?:why|where|how|what next|then what|tell me more|"
                        r"still not working|stripe|shopify|github|paystack|custom hmac)[?.! ]*",
                        question, re.I,
                    )
                ) or re.search(
                    r"\b(my|our|this|why|fix|setup|configure|create|add|delete|not|"
                    r"unavailable|paused|enable|disable|show|check|how many|503)\b",
                    question, re.I,
                )
            ):
                tip = dashboard_guidance(question, prior_user_questions, project)
                if tip:
                    intent = (tip, None)
                    followup = None
            if intent and intent[1]:
                intent = ("I can guide you without changing anything. Which dashboard setting "
                          "are you trying to update?", None)
        if explicit_human:
            # Keep unauthenticated/legacy prompts deterministic and read-only.
            # Older intent helpers may otherwise emit a UI action intended
            # for the retired support contact widget.
            intent = None
            friendly = canned_answer(question)
        else:
            friendly = (
                None if blocked or intent or summary_mode
                else (direct[0] if direct else None) or price_answer or policy_answer or (
                    None if followup else canned_answer(question)
                )
            )
        explicit_event_id = requested_event_id(question)
        diagnostic_continuation = bool(
            explicit_event_id and (is_diagnostics_question(earlier_user)
                                   or resolve_status_guidance(earlier_user))
        )
        safe_diagnostics = (
            not blocked and not intent and not summary_mode
            and (is_diagnostics_question(question) or diagnostic_continuation)
        )
        source_list = (
            direct[1] if direct else
            ([{"title": "Pricing", "url": "/pricing", "excerpt": ""}]
             + ([{"title": "Billing and Refund Policy", "url": "/billing-policy", "excerpt": ""}]
                if held_policy or '[Billing and Refund Policy]' in price_answer else []))
            if price_answer else
            [{"title": "Billing and Refund Policy",
              "url": "/billing-policy", "excerpt": ""}]
            if policy_answer else
            [{"title": "Delivery recovery", "url": "/docs#delivery-recovery", "excerpt": ""}]
            if safe_diagnostics and not friendly else
            [] if blocked or friendly or intent or summary_mode or followup
            else retrieve(question)
        )
        diagnostic_project, diagnostic_reply = project, None
        diagnostic_used = False
        if safe_diagnostics and not friendly:
            if diagnostic_project is None:
                diagnostic_project, diagnostic_reply = infer_diagnostic_project(
                    request.user, question
                )
            event_id = data.get("event_id") or explicit_event_id
            if (
                diagnostic_project is not None and not event_id
                and needs_specific_event_id(question)
            ):
                diagnostic_reply = DIAGNOSTICS_EVENT_ID_REPLY
            elif diagnostic_project is not None:
                try:
                    project_status = status_for_project(diagnostic_project, event_id)
                except go_history.GoHistoryUnavailable:
                    diagnostic_reply = DIAGNOSTICS_UNAVAILABLE_REPLY
                else:
                    diagnostic_used = True
                    diagnostic_reply = (
                        f"I checked {project_context(diagnostic_project)}. "
                        + diagnostic_summary(project_status)
                    )
        previous = list(
            conv.messages.order_by("-created_at")
            .values("role", "content")[:24 if summary_mode else 8]
        )
        previous.reverse()
        # Discard unsafe historical AI outputs and previous probing questions
        # instead of feeding them back into the model as apparent evidence.
        previous = [
            item for item in previous
            if (item["role"] == SupportMessage.Role.ASSISTANT and is_safe_answer(item["content"])
                and not stored_text_has_credentials(item["content"]))
            or (
                item["role"] == SupportMessage.Role.USER
                and not is_private_question(item["content"])
            )
        ]
        if followup and not intent and not friendly and not safe_diagnostics:
            friendly, source_list = contextual_answer(followup, previous, question)
        if not friendly and not followup and not intent and source_list:
            # Answer broad onboarding questions without paying for generation.
            # Keep conversational follow-ups in the context-aware path.
            guide = direct_reviewed_reply(source_list, question)
            if guide and (not previous or source_list[0]["title"] in (STORE, PROVIDERS)):
                friendly = guide
                source_list = source_list[:1]
        with transaction.atomic():
            locked = SupportConversation.objects.select_for_update().filter(
                pk=conv.pk, user_id=request.user.pk if request.user.is_authenticated else None,
            ).first()
            if not locked or not readable_lookup_scope(request.user, locked):
                raise PermissionDenied("Conversation unavailable.")
            if request.user.is_authenticated:
                ticket = _visible_active_ticket(request.user, locked)
                if ticket:
                    return _handoff_conflict(ticket)
            SupportMessage.objects.create(
                conversation=locked, role=SupportMessage.Role.USER, content=question,
            )
            SupportConversation.objects.filter(pk=locked.pk).update(updated_at=timezone.now())
        if guidance and project:
            # Local diagnostics can contain names and inventory. Keep them out of inference.
            previous = [item for item in previous if item["role"] == SupportMessage.Role.USER]
        message_list = [*previous, {"role": "user", "content": question}]
        refs = approved_references(source_list)

        def generate():
            answer = []
            usage = {"prompt": 0, "completion": 0}
            ui_action = None
            try:
                yield sse("start", {"conversation": token, "references": refs,
                                    **({"id": str(conv.pk)} if guidance else {})})
                if blocked:
                    result = PRIVATE_REPLY
                elif intent:
                    result, ui_action = intent
                elif friendly:
                    result = friendly
                elif safe_diagnostics:
                    result = diagnostic_reply
                elif summary_mode and not previous:
                    result = "We've only just started this conversation."
                elif not source_list and not summary_mode:
                    result = UNVERIFIED_REPLY
                elif not settings.SUPPORT_AI_API_KEY:
                    # Deterministic guidance and authorized scoped reads work even
                    # without inference. Never contact an unconfigured provider.
                    guide = None if summary_mode else outage_reviewed_reply(source_list, question)
                    result = (
                        "Here is verified general guidance:\n\n" + guide
                        + "\n\nIf you are still blocked, ask me to help open a support request."
                        if guide else UNVERIFIED_REPLY
                    )
                else:
                    # Never forward model deltas as they arrive. A bad answer
                    # cannot be retracted after a streamed token is disclosed.
                    try:
                        for kind, value in stream_answer(
                            messages=message_list,
                            references=source_list,
                            project_status=None,
                            mode="summary" if summary_mode else (
                                "dashboard" if guidance else "support"
                            ),
                        ):
                            if kind == "usage":
                                usage = value
                            elif kind == "delta" and isinstance(value, str):
                                answer.append(value)
                        generated = "".join(answer).strip()
                    except (httpx.HTTPError, ValueError, RuntimeError) as error:
                        logger.warning(
                            "Support provider interrupted: category=%s (no content logged)",
                            provider_failure_category(error),
                        )
                        guide = None if summary_mode else outage_reviewed_reply(
                            source_list, question,
                        )
                        result = (
                            "I couldn't finish a tailored answer. Here is verified general "
                            "guidance:\n\n" + guide
                            + "\n\nIf you're still blocked, ask me to help open a support request."
                            if guide else
                            "I couldn't finish a tailored answer. I don't have enough verified "
                            "information to answer that safely. Check the related documentation "
                            "or ask me to help open a support request if you're still blocked."
                        )
                    else:
                        if not is_safe_answer(generated) or stored_text_has_credentials(generated):
                            # A benign question is not a request for private operations.
                            # Discard unsafe generated text and offer only reviewed guidance.
                            result = (
                                None if summary_mode else outage_reviewed_reply(
                                    source_list, question,
                                )
                            ) or UNVERIFIED_REPLY
                        elif not is_safe_generated_answer(generated):
                            result = (
                                "I could not verify that response. No action was completed. "
                                "Please use the documented support or billing flow."
                            )
                        else:
                            result = generated
                if not is_safe_answer(result) or stored_text_has_credentials(result):
                    result, ui_action = PRIVATE_REPLY, None
                with transaction.atomic():
                    locked = SupportConversation.objects.select_for_update().filter(
                        pk=conv.pk,
                    ).first()
                    if not locked or not readable_lookup_scope(request.user, locked):
                        raise PermissionDenied("Conversation unavailable.")
                    handed_over = (
                        _visible_active_ticket(request.user, locked)
                        if request.user.is_authenticated else None
                    )
                    if not handed_over:
                        if diagnostic_used:
                            allowed = readable_project_scope(
                                request.user, [str(diagnostic_project.pk)]
                            )
                            if allowed:
                                record_project_scope(locked, [diagnostic_project])
                            else:
                                result = "I can no longer verify access to that project."
                        message = SupportMessage.objects.create(
                            conversation=conv, role=SupportMessage.Role.ASSISTANT,
                            content=result, references=refs if result != PRIVATE_REPLY else [],
                        )
                if handed_over:
                    yield sse("error", {
                        "detail": "Human support is handling this conversation. "
                                  "Your message was not sent to the agent. "
                                  "Open your ticket to send it.",
                        "human_ticket_id": str(handed_over.pk),
                    })
                    return
                SupportConversation.objects.filter(pk=conv.pk).update(
                    prompt_tokens=F("prompt_tokens") + usage["prompt"],
                    completion_tokens=F("completion_tokens") + usage["completion"],
                    updated_at=timezone.now(),
                )
                if ui_action and not guidance:
                    yield sse("action", {"kind": ui_action})
                for offset in range(0, len(result), 400):
                    yield sse("delta", {"text": result[offset:offset + 400]})
                yield sse("done", {"id": str(message.pk)})
            except PermissionDenied:
                yield sse("error", {"detail": "Conversation unavailable."})
            except (httpx.HTTPError, ValueError, RuntimeError, json.JSONDecodeError):
                logger.warning("Support AI request failed (no content logged)")
                yield sse("error", {"detail": "Support could not answer. Please try later."})

        return chat_stream(generate())


class FeedbackInput(serializers.Serializer):
    conversation = serializers.CharField(max_length=500)
    message_id = serializers.UUIDField()
    helpful = serializers.BooleanField()


class SupportFeedbackView(APIView):
    authentication_classes = [ControlPlaneTokenAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(request=FeedbackInput, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        form = FeedbackInput(data=request.data)
        form.is_valid(raise_exception=True)
        bucket(request, purpose="feedback", limit=30)
        conv = get_conversation(request, form.validated_data["conversation"])
        updated = conv.messages.filter(
            pk=form.validated_data["message_id"], role=SupportMessage.Role.ASSISTANT
        ).update(feedback=1 if form.validated_data["helpful"] else -1)
        return Response({"saved": bool(updated)})


class TicketInput(serializers.Serializer):
    subject = serializers.CharField(min_length=5, max_length=160)
    description = serializers.CharField(min_length=15, max_length=4000)
    category = serializers.ChoiceField(choices=SupportTicket.Category.choices)
    email = serializers.EmailField(required=False, allow_blank=True)
    project_id = serializers.UUIDField(required=False)
    conversation = serializers.CharField(required=False, max_length=500)
    website = serializers.CharField(required=False, allow_blank=True)
    guest_portal = serializers.BooleanField(required=False, default=False)

    def validate_subject(self, value):
        return safe_text(value)

    def validate_description(self, value):
        return safe_text(value)


class SupportTicketView(APIView):
    authentication_classes = [ControlPlaneTokenAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(request=TicketInput, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        form = TicketInput(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        bucket(request, purpose="tickets", limit=8 if request.user.is_authenticated else 2)
        wants_guest = data["guest_portal"] and not request.user.is_authenticated
        # Honeypot responses never create tickets or send mail.
        if data.get("website"):
            return Response({"detail": "Request received."}, status=202)
        project = resolve_project(request, data.get("project_id"))
        email = (
            request.user.email or request.user.username
            if request.user.is_authenticated
            else data.get("email")
        )
        if not email:
            return Response({"detail": "Email is required."}, status=400)
        conv = (
            get_conversation(request, data["conversation"], project=project)
            if data.get("conversation")
            else None
        )
        if conv and conv.project_id != (project.pk if project else None):
            raise PermissionDenied("Select the conversation's project before attaching it.")
        with transaction.atomic():
            if conv:
                conv = SupportConversation.objects.select_for_update().filter(pk=conv.pk).first()
                if not conv:
                    raise PermissionDenied("Conversation unavailable.")
                if request.user.is_authenticated:
                    existing = SupportTicket.objects.filter(
                        user=request.user, conversation=conv, in_app=True,
                        status__in=[SupportTicket.Status.OPEN, SupportTicket.Status.IN_PROGRESS],
                    ).order_by("-created_at").first()
                    if existing:
                        return Response(
                            {"reference": existing.reference, "status": existing.status,
                             "ticket_id": str(existing.pk), "in_app": True},
                            headers={"Cache-Control": "private, no-store"},
                        )
            ticket = SupportTicket.objects.create(
                user=request.user if request.user.is_authenticated else None,
                account=project.account if project else None,
                project=project,
                conversation=conv,
                attached_project_ids=(
                    conversation_project_scope(conv)
                    if conv and request.user.is_authenticated else []
                ),
                in_app=request.user.is_authenticated,
                email=email,
                subject=data["subject"],
                description=data["description"],
                category=data["category"],
                priority=(
                    SupportTicket.Priority.URGENT
                    if data["category"] == SupportTicket.Category.SECURITY
                    else SupportTicket.Priority.HIGH
                    if (data["category"] in ("refund", "dispute", "account")
                        or priority_support(project))
                    else SupportTicket.Priority.NORMAL
                ),
            )
            confirmation = (
                "We received your request. Reference: " + ticket.reference
                + "\nOur team will review it. Please do not share secret credentials."
            )
            if wants_guest:
                from .guest_credentials import email_binding
                from .models import SupportGuestAccess

                SupportGuestAccess.objects.create(ticket=ticket, email_digest=email_binding(email))
                # Keep the mailbox-verification API available, but do not email
                # an invitation until the corresponding public frontend exists.
            # The DB outbox survives broker or Resend failures.
            new_notification(
                ticket, "confirmation", email, "Hookstride support " + ticket.reference,
                confirmation,
            )
            if settings.SUPPORT_NOTIFICATION_EMAIL:
                new_notification(
                    ticket, "escalation", settings.SUPPORT_NOTIFICATION_EMAIL,
                    "Hookstride support escalation " + ticket.reference,
                    "New support ticket " + ticket.reference
                    + "\nCategory: " + ticket.category + "\nPriority: " + ticket.priority
                    + "\nReview the ticket and any attached Support chat.",
                )
            transaction.on_commit(enqueue_notifications)
        result = Response(
            {"reference": ticket.reference, "status": ticket.status,
             **({"ticket_id": str(ticket.pk), "in_app": True} if ticket.in_app else {}),
             **({"guest_ticket_id": str(ticket.pk)} if wants_guest else {})},
            status=status.HTTP_201_CREATED,
        )
        result["Cache-Control"] = "no-store"
        return result


class StaffTicketsView(APIView):
    authentication_classes = [ControlPlaneTokenAuthentication]

    @extend_schema(operation_id="support_admin_tickets_list", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        if not request.user.is_authenticated or not request.user.is_staff:
            raise PermissionDenied("Support staff only.")
        from django.db.models import Case, When

        tickets = SupportTicket.objects.select_related("project").order_by(
            Case(
                When(priority=SupportTicket.Priority.URGENT, then=0),
                When(priority=SupportTicket.Priority.HIGH, then=1),
                default=2,
            ),
            "-created_at", "-pk",
        )
        state = request.query_params.get("status", "")
        category = request.query_params.get("category", "")
        if state:
            tickets = tickets.filter(status=state)
        if category:
            tickets = tickets.filter(category=category)
        if state and state not in SupportTicket.Status.values:
            raise serializers.ValidationError({"status": "Invalid ticket status."})
        reference = request.query_params.get("reference", "").strip().upper()
        if reference:
            if not re.fullmatch(r"HS-[0-9A-F]{12}", reference):
                raise serializers.ValidationError({"reference": "Invalid ticket reference."})
            # A reference is the first 12 hexadecimal digits of the UUID.
            # Keep the lookup indexed and return all matches if two IDs share a prefix.
            prefix = reference[3:]
            tickets = tickets.filter(id__range=(
                uuid.UUID(hex=prefix + "0" * 20),
                uuid.UUID(hex=prefix + "f" * 20),
            ))
        page = serializers.IntegerField(min_value=1, max_value=100000).run_validation(
            request.query_params.get("page", "1")
        )
        page_size = 100
        start = (page - 1) * page_size
        batch = list(tickets[start:start + page_size + 1])
        response = Response({
            "tickets": [
                {
                    "id": str(t.pk), "reference": t.reference,
                    "subject": redact_stored_text(t.subject),
                    "category": t.category, "priority": t.priority,
                    "status": t.status,
                    "project": str(t.project_id) if t.project_id else None,
                    "created_at": t.created_at.isoformat(),
                } for t in batch[:page_size]
            ],
            "next_page": page + 1 if len(batch) > page_size else None,
        })
        response["Cache-Control"] = "private, no-store"
        return response


class StaffTicketInput(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=SupportTicket.Status.choices, required=False
    )
    note = serializers.CharField(max_length=4000, required=False)
    reply = serializers.BooleanField(default=False)


class StaffTicketDetailView(APIView):
    authentication_classes = [ControlPlaneTokenAuthentication]

    def _ticket(self, request, ticket_id):
        if not request.user.is_authenticated or not request.user.is_staff:
            raise PermissionDenied("Support staff only.")
        try:
            return SupportTicket.objects.get(pk=ticket_id)
        except SupportTicket.DoesNotExist:
            raise PermissionDenied("Ticket unavailable.") from None

    @extend_schema(operation_id="support_admin_ticket_get", responses=OpenApiTypes.OBJECT)
    def get(self, request, ticket_id):
        ticket = self._ticket(request, ticket_id)
        messages = []
        if ticket.transcript_shared and ticket.conversation_id:
            messages = [
                {"role": m.role, "content": redact_transcript_message(m)}
                for m in ticket.conversation.messages.all()[:40]
            ]
        response = Response({
            "reference": ticket.reference, "email": ticket.email,
            "subject": redact_stored_text(ticket.subject),
            "description": redact_stored_text(ticket.description),
            "category": ticket.category, "status": ticket.status,
            "priority": ticket.priority, "conversation": messages,
            "notes": [
                {"content": redact_stored_text(n.content), "public": n.is_public,
                    "customer": n.is_customer,
                    "created_at": n.created_at}
                for n in ticket.notes.all()
            ],
        })
        response["Cache-Control"] = "private, no-store"
        return response

    @extend_schema(
        operation_id="support_admin_ticket_update",
        request=StaffTicketInput,
        responses=OpenApiTypes.OBJECT,
    )
    def post(self, request, ticket_id):
        ticket = self._ticket(request, ticket_id)
        form = StaffTicketInput(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        if data.get("reply") and not data.get("note"):
            return Response({"detail": "A reply needs a message."}, status=400)
        with transaction.atomic():
            # Serialize legacy dashboard writes with the Ops desk versioned writes.
            ticket = lock_staff_ticket(ticket.pk)
            if ticket is None:
                raise PermissionDenied("Ticket unavailable.")
            # A durable automatic handoff has one versioned Ops write authority.
            # Legacy control-token staff writes cannot bypass claim/version checks.
            if is_automatic_handoff(ticket) or (ticket.in_app and ticket.assigned_to_id):
                raise PermissionDenied("Use the claimed ticket in the operator support desk.")
            if conflicting_handover(ticket, data.get("status")):
                return Response({"detail": "Another active ticket handles this chat."}, status=409)
            if "status" in data and ticket.status != data["status"]:
                previous_status = ticket.status
                ticket.status = data["status"]
                fields = ["status", "updated_at"]
                if ticket.status in (SupportTicket.Status.RESOLVED, SupportTicket.Status.CLOSED):
                    if previous_status not in (
                        SupportTicket.Status.RESOLVED, SupportTicket.Status.CLOSED,
                    ):
                        ticket.resolution_at = timezone.now()
                        fields.append("resolution_at")
                else:
                    ticket.resolution_at = None
                    ticket.satisfaction = None
                    fields.extend(["resolution_at", "satisfaction"])
                ticket.save(update_fields=fields)
                new_notification(
                    ticket, "status", ticket.email,
                    "Hookstride support " + ticket.reference,
                    "Your support ticket " + ticket.reference
                    + " is now " + ticket.get_status_display() + ".",
                )
            if data.get("note"):
                note = SupportTicketNote.objects.create(
                    ticket=ticket, author=request.user,
                    content=safe_text(data["note"]), is_public=data["reply"],
                )
                ticket.save(update_fields=["updated_at"])
                if note.is_public:
                    new_notification(
                        ticket, "reply", ticket.email,
                        "Hookstride support reply " + ticket.reference,
                        reply_notification_body(ticket, note.content),
                    )
            transaction.on_commit(enqueue_notifications)
        return Response({"reference": ticket.reference, "status": ticket.status})
