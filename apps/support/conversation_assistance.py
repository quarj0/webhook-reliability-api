"""Verified, project-scoped answers and navigation for conversational support.

The model cannot run these queries or execute account mutations. The server
classifies narrow requests and attaches a UI action, never an authorization.
"""
import re

from django.conf import settings
from django.utils import timezone

from apps.ingress.models import IncomingSource
from apps.webhooks.models import Endpoint, Event


def is_summary_request(question):
    return bool(re.search(
        r"\b(?:summari[sz]e|recap|what (?:have we|did we) discuss|"
        r"conversation so far|our discussion so far)\b", question, re.I,
    ))


def _safe_label(label):
    """Render a database-provided project label as literal Markdown text."""
    text = str(label or "").replace("\n", " ").replace("\r", " ")[:120]
    text = re.sub(r"[\x00-\x1f\x7f]", "", text)
    return re.sub(r"([\\`*_{}\[\]()#+.!|>~-])", r"\\\1", text)


def project_context(project):
    if project is None:
        return None
    return (
        f"**{_safe_label(project.name)}** in workspace "
        f"**{_safe_label(project.account.name)}**"
    )


def _project_required(project):
    if project is None:
        return (
            "I can check that for you. Open the project you want to inspect "
            "in your dashboard first, then ask me again.",
            "select_project",
        )
    return None


def _normalize_product_words(value):
    return (value.casefold()
            .replace("deestination", "destination")
            .replace("destionation", "destination")
            .replace("recieving", "receiving"))


def _topic(question):
    question = _normalize_product_words(question)
    if re.search(
        r"\b(?:destinations?|receivers?|(?:receiving|receiver|webhook)\s+"
        r"endpoints?|endpoints?)\b", question, re.I,
    ):
        return "destination"
    if re.search(r"\b(?:incoming|connection|source|routing|route)\b", question, re.I):
        return "connection"
    return None


def _is_action_request(question):
    return bool(re.search(
        r"\b(?:add|create|set\s*up|configure|change|edit|update|delete|"
        r"remove|disable|enable|pause|resume|connect|manage|"
        r"replace|switch|correct|fix|modify)\b", question, re.I,
    ))


def verified_reply(question, previous_user_question, project):
    """Return (answer, safe UI action), or None to use documentation/model."""
    text = _normalize_product_words(question).strip()
    earlier_topic = _topic(previous_user_question or "")

    if re.search(
        r"\b(?:human(?:\s+(?:help|support|agent))?|real person|"
        r"talk to (?:a |an )?(?:person|human|agent)|"
        r"someone from support|live agent)\b", text,
    ):
        return (
            "Of course. I can help you send this conversation to our support "
            "team. Review the issue summary and submit the ticket when you're ready.",
            "ticket",
        )

    if re.search(r"\brefund(?:s|ing)?\b", text):
        if project is None:
            return (
                "Refund tickets need a confirmed payment in the billed project. "
                "Choose the project before submitting a reference. Pending, "
                "failed and abandoned checkouts are not refundable; report a "
                "billing discrepancy if funds were deducted.",
                "select_project",
            )
        return (
            f"For {project_context(project)}, I can help request a refund "
            "for a confirmed payment. The standard unused-purchase period is "
            "14 calendar days after successful payment. Older or partially "
            "used purchases, duplicate or incorrect charges, service incidents "
            "and legal exceptions are assessed individually. Enter the payment "
            "reference and reason in the refund form. The server checks the "
            "project payment before creating a ticket; no refund is issued automatically.",
            "refund_ticket",
        )

    if re.search(
        r"\b(?:chargeback|payment\s+dispute|disputed\s+charge)\b", text,
    ) and re.search(
        r"\b(?:request|need|want|can|help|issue|open|create|submit|process|"
        r"get|start|how)\b", text,
    ):
        return (
            "I can help submit a payment dispute ticket for human review. "
            "Review the details before sending; I cannot change billing from chat.",
            "ticket",
        )

    if re.search(
        r"\b(?:which|what)\s+(?:workspace|project)\b", text,
    ) and re.search(
        r"\b(?:check|inspect|diagnos|review|select|using|working|in|on|look)\w*\b",
        text,
    ):
        missing = _project_required(project)
        if missing:
            return missing
        return (f"I'm checking {project_context(project)}. "
                "I only inspect information that belongs to this selected project.", None)

    if re.search(
        r"\b(?:how many|number of|count|total)\b.{0,70}"
        r"\b(?:destination|receiver)s?\b|"
        r"\b(?:destination|receiver)s?\b.{0,50}\b(?:count|total)\b",
        text,
    ) or re.search(r"\b(?:show|list|view)\b.{0,40}\bdestinations?\b", text):
        missing = _project_required(project)
        if missing:
            return missing
        destinations = Endpoint.objects.filter(project=project)
        total = destinations.count()
        active = destinations.filter(is_active=True).count()
        return (
            f"I checked {project_context(project)}: **{total} destinations**, "
            f"including **{active} active**. You can view the configured "
            "destinations in Project assistance.",
            "project_actions",
        )

    if re.search(
        r"\b(?:how many|number of|count|total|show|list|view)\b.{0,70}"
        r"\b(?:incoming\s+)?(?:connections?|sources?)\b",
        text,
    ):
        missing = _project_required(project)
        if missing:
            return missing
        if not settings.WEBHOOK_INGRESS_ENABLED:
            return ("Incoming connections aren't available in this environment.", None)
        sources = IncomingSource.objects.filter(project=project)
        return (
            f"I checked {project_context(project)}: **{sources.count()} incoming "
            f"connections**, including **{sources.filter(is_active=True).count()} "
            "active**. Open Project assistance to review them.",
            "project_actions",
        )

    if re.search(
        r"\b(?:how many|number of|count|total)\b.{0,80}"
        r"\b(?:fail(?:ed|ures?)?|events?|deliveries?)\b.{0,50}\b(?:today)\b|"
        r"\b(?:how many|number of|count|total)\b.{0,80}\b(?:failed|failures?)\b",
        text,
    ):
        missing = _project_required(project)
        if missing:
            return missing
        events = Event.objects.filter(endpoint__project=project)
        period = "overall"
        if re.search(r"\btoday\b", text):
            now = timezone.now()
            start = now.replace(hour=0, minute=0, second=0, microsecond=0)
            events = events.filter(created_at__gte=start)
            period = "since midnight UTC today"
        failures = events.filter(status=Event.Status.FAILED).count()
        return (
            f"For {project_context(project)}, I found **{failures} failed "
            f"delivery events** {period}. Open Project assistance for recent "
            "delivery statuses and troubleshooting hints.",
            "project_actions",
        )

    topic = _topic(question)
    deictic = bool(re.search(
        r"\b(?:do (?:it|that) for me|please do (?:it|that)|"
        r"(?:can|could) you (?:do|handle) (?:it|that)(?: for me)?|"
        r"set it up for me|go ahead)\b", text,
    ))
    if not topic and deictic:
        topic = earlier_topic
    asks_for_instructions = bool(re.match(
        r"^how\s+(?:do|can|should|would)\s+i\b", text,
    ))
    if topic and (_is_action_request(question) or deictic) and not asks_for_instructions:
        missing = _project_required(project)
        if missing:
            return (
                "I can help prepare that, but first open the relevant project in "
                "your dashboard. I cannot make account changes from a chat "
                "instruction alone.",
                "select_project",
            )
        if topic == "destination" and re.search(
            r"\b(?:edit|update|change|replace|switch|correct|fix|modify)\b", text,
        ):
            return (
                f"Yes. I can help edit the receiving endpoint in "
                f"{project_context(project)}. Select the destination, review "
                "its existing and proposed HTTPS URLs, and confirm the change. "
                "Nothing is changed until you approve.",
                "destination_edit",
            )
        if (topic == "destination" and re.search(
            r"\b(?:add|create|set\s*up|configure)\b", text,
        )) or (topic == "destination" and deictic and not _is_action_request(question)):
            return (
                f"Yes. I can prepare a destination in {project_context(project)}. "
                "Add its name and HTTPS receiver URL, review the details, and "
                "confirm creation. Nothing is created by this message.",
                "destination",
            )
        return (
            f"I can help manage that in {project_context(project)}. "
            "Open Project assistance, choose the operation, review its exact "
            "changes, and confirm. Your permissions are checked again before "
            "anything changes.",
            "project_actions",
        )
    return None
