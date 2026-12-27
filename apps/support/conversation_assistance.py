"""Verified, project-scoped answers and navigation for conversational support.

The model cannot run these queries or execute account mutations. The server
classifies narrow requests and attaches a UI action, never an authorization.
"""
import re
import uuid

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.ingress.models import IncomingSource
from apps.support.billing_context import verified_read_reply
from apps.support.public_guidance import capability_question
from apps.webhooks.models import Endpoint, Event, Project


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



_ID_KIND = re.compile(
    r"\b(?:source|sender|connection|project)(?:['’]s)?\s+(?:id|uuid|identifier)\b|"
    r"\b(?:id|uuid)\s+(?:of|for)\s+(?:my\s+|the\s+)?"
    r"(?:source|sender|connection|project)\b",
    re.I,
)
_MAX_ID_CHOICES = 20


def _id_kind(text):
    match = _ID_KIND.search(text)
    if not match:
        return None
    return "project" if "project" in match.group(0).lower() else "source"


def _accessible_projects(user):
    if not getattr(user, "is_authenticated", False):
        return []
    return list(Project.objects.filter(
        is_active=True, account__is_active=True,
        account__memberships__user=user, account__memberships__is_active=True,
    ).select_related("account").distinct().order_by(
        "account__name", "name", "pk"
    )[:_MAX_ID_CHOICES + 1])


def _choice(text, items, offered_ids):
    """Resolve a choice against offered stable IDs and *current* permissions."""
    by_id = {str(item.pk): item for item in items}
    offered = [key for key in offered_ids if isinstance(key, str)][: _MAX_ID_CHOICES]
    requested = text.strip().strip("?! .").casefold()
    if requested.isascii() and requested.isdecimal():
        number = int(requested)
        return by_id.get(offered[number - 1]) if 1 <= number <= len(offered) else None
    if re.fullmatch(r"[0-9a-f-]{36}", requested):
        return by_id.get(requested) if requested in offered else None
    matches = [
        by_id[key] for key in offered if key in by_id
        and by_id[key].name.strip().casefold() == requested
    ]
    return matches[0] if len(matches) == 1 else None


def record_project_scope(conversation, projects):
    """Persist provenance even after a numbered selection has completed."""
    if conversation is None:
        return
    with transaction.atomic():
        locked = type(conversation).objects.select_for_update().get(pk=conversation.pk)
        state = locked.lookup_context if isinstance(locked.lookup_context, dict) else {}
        previous = state.get("authorized_project_ids", [])
        if not isinstance(previous, list):
            previous = []
        ids = {item for item in previous if isinstance(item, str)}
        ids.update(str(item.pk) for item in projects)
        # Each chat is bounded to 40 messages. Never silently truncate provenance.
        if len(ids) > 1000:
            raise ValueError("Too many projects in this support conversation.")
        next_state = {**state, "authorized_project_ids": sorted(ids)}
        if next_state != state:
            locked.lookup_context = next_state
            locked.save(update_fields=["lookup_context"])
        conversation.lookup_context = locked.lookup_context


def normalize_project_scope(raw_ids):
    """Validate bounded, stored project provenance without trusting malformed JSON."""
    if not isinstance(raw_ids, list) or len(raw_ids) > 1000:
        return None
    try:
        if any(not isinstance(value, str) for value in raw_ids):
            return None
        return sorted({str(uuid.UUID(value)) for value in raw_ids})
    except (ValueError, AttributeError, TypeError):
        return None


def conversation_project_scope(conversation):
    """Return the complete recorded project scope, or None when unverifiable."""
    if not isinstance(conversation.lookup_context, dict):
        return None
    raw_ids = conversation.lookup_context.get("authorized_project_ids", [])
    ids = normalize_project_scope(raw_ids)
    if ids is None:
        return None
    if conversation.project_id:
        ids = sorted(set(ids) | {str(conversation.project_id)})
    # Legacy unscoped ID answers predate provenance and cannot be
    # independently reauthorized: refuse their replay, not all public chat.
    if not ids and conversation.user_id and conversation.project_id is None:
        sensitive = (
            Q(content__icontains="Project ID:")
            | Q(content__icontains="Source ID:")
            | Q(content__icontains="Which project?")
            | Q(content__icontains="Which project contains the source")
            | Q(content__icontains="Which source in")
        )
        if conversation.messages.filter(role="assistant").filter(sensitive).exists():
            return None
    return ids if len(ids) <= 1000 else None


def readable_project_scope(user, raw_ids):
    ids = normalize_project_scope(raw_ids)
    if ids is None:
        return False
    if not ids:
        return True
    if not getattr(user, "is_authenticated", False):
        return False
    accessible_count = Project.objects.filter(
        pk__in=ids, is_active=True, account__is_active=True,
        account__memberships__user=user,
        account__memberships__is_active=True,
    ).distinct().count()
    return accessible_count == len(ids)


def readable_lookup_scope(user, conversation):
    """Fail closed when memberships backing stored tenant answers are gone."""
    return readable_project_scope(user, conversation_project_scope(conversation))


def _save_lookup(conversation, kind=None, items=(), project_id=None):
    if conversation is None:
        return
    with transaction.atomic():
        locked = type(conversation).objects.select_for_update().get(pk=conversation.pk)
        previous = (
            locked.lookup_context if isinstance(locked.lookup_context, dict) else {}
        )
        # Clearing a pending choice must not clear authorization provenance.
        state = {}
        if previous.get("authorized_project_ids"):
            state["authorized_project_ids"] = previous["authorized_project_ids"]
        if kind:
            state.update({
                "kind": kind,
                "choices": [str(item.pk) for item in items[:_MAX_ID_CHOICES]],
            })
        if state and project_id:
            state["project_id"] = str(project_id)
        if locked.lookup_context != state:
            locked.lookup_context = state
            locked.save(update_fields=["lookup_context"])
        conversation.lookup_context = locked.lookup_context


def _id_result(item, kind, project):
    if kind == "project":
        return (f"**{_safe_label(item.name)}** "
                f"({_safe_label(item.account.name)}) — Project ID: `{item.pk}`", None)
    return (f"**{_safe_label(item.name)}** in "
            f"**{_safe_label(project.name)}** — Source ID: `{item.pk}`", None)


def _choose_source(project, conversation, source_name=""):
    record_project_scope(conversation, [project])
    # An explicit UUID remains usable even when the discovery list is capped.
    identifier = re.search(r"(?<![a-f0-9])[0-9a-f-]{36}(?![a-f0-9])", source_name, re.I)
    requested = identifier.group(0) if identifier else ""
    if requested:
        try:
            selected_id = uuid.UUID(requested)
        except ValueError:
            return ("That Source ID is not valid.", None)
        source = IncomingSource.objects.filter(
            project=project, pk=selected_id,
        ).first()
        if source:
            _save_lookup(conversation)
            return _id_result(source, "source", project)
        return ("That source is not accessible in the selected project.", None)
    sources = list(IncomingSource.objects.filter(project=project).order_by(
        "name", "pk"
    )[:_MAX_ID_CHOICES + 1])
    if not sources:
        _save_lookup(conversation)
        return (f"No incoming sources found in **{_safe_label(project.name)}**.", None)
    if len(sources) == 1:
        _save_lookup(conversation)
        return _id_result(sources[0], "source", project)
    matches = [s for s in sources if s.name.strip().casefold() == source_name.casefold()]
    if len(matches) == 1:
        _save_lookup(conversation)
        return _id_result(matches[0], "source", project)
    if len(sources) > _MAX_ID_CHOICES:
        # Keep the scoped project for the next UUID-only reply.
        _save_lookup(conversation, "source_uuid", project_id=project.pk)
        return ("This project has more than 20 sources. Open Connections to select "
                "the source, or ask for a source by its UUID.", None)
    _save_lookup(conversation, "source", sources, project.pk)
    choices = "\n".join(
        f"{i}. {_safe_label(source.name)}"
        for i, source in enumerate(sources, 1)
    )
    return (f"Which source in **{_safe_label(project.name)}**?\n\n"
            f"{choices}\n\nReply with a number, exact unique name, or UUID.", None)


def verified_identifier_reply(
    question, earlier_question, project, user, previous_answer="", conversation=None
):
    """Read-only, persisted, membership-scoped project/source ID selection."""
    if not getattr(user, "is_authenticated", False):
        return None
    kind = _id_kind(question)
    state = conversation.lookup_context if conversation and isinstance(
        conversation.lookup_context, dict
    ) else {}
    projects = _accessible_projects(user)

    # Human escalation must remain reachable even while choosing an ID.
    # Do not treat this as an invalid numbered or UUID selection.
    if state and not kind and re.search(
        r"\b(?:human(?:\s+(?:help|support|agent))?|real person|"
        r"talk to (?:a |an )?(?:person|human|agent)|"
        r"someone from support|live agent)\b",
        question, re.I,
    ):
        _save_lookup(conversation)
        return None

    # Any explicit new ID question starts a new lookup; stale choices do not carry over.
    if state and not kind and state.get("kind") in {
        "project", "source_project", "source", "source_uuid",
    }:
        offered = state.get("choices", [])
        if state["kind"] in {"project", "source_project"}:
            selection = _choice(question, projects, offered)
            if selection and (project is None or project.pk == selection.pk):
                if state["kind"] == "project":
                    record_project_scope(conversation, [selection])
                    _save_lookup(conversation)
                    return _id_result(selection, "project", selection)
                return _choose_source(selection, conversation)
        else:
            saved_id = state.get("project_id")
            selected = (
                Project.objects.filter(
                    pk=saved_id,
                    is_active=True, account__is_active=True,
                    account__memberships__user=user,
                    account__memberships__is_active=True,
                ).select_related("account").first()
                if isinstance(saved_id, str)
                and re.fullmatch(r"[0-9a-f-]{36}", saved_id, re.I)
                else None
            )
            if selected and (project is None or project.pk == selected.pk):
                if state["kind"] == "source_uuid":
                    if re.search(r"[0-9a-f-]{36}", question, re.I):
                        return _choose_source(selected, conversation, question)
                    # UUID lookup is only pending, not a modal interaction:
                    # unrelated requests must reach normal help/escalation.
                    _save_lookup(conversation)
                    return None
                sources = list(IncomingSource.objects.filter(
                    project=selected, pk__in=offered[:_MAX_ID_CHOICES],
                ))
                selection = _choice(question, sources, offered)
                if selection:
                    _save_lookup(conversation)
                    return _id_result(selection, "source", selected)
        if len(question.strip()) <= 120 and not re.search(
            r"^\s*(?:how|why|what|where|can|could|please|help)\b", question, re.I
        ):
            return ("I couldn't match that choice. Reply with one of the listed "
                    "numbers, an exact unique name, or UUID.", None)
        _save_lookup(conversation)

    if not kind:
        earlier_kind = _id_kind(earlier_question or "")
        if earlier_kind and re.search(
            r"\b(?:give|show|copy|send|tell|here|it|can|could)\b", question, re.I
        ) or earlier_kind and re.fullmatch(r"[0-9a-f-]{36}", question.strip(), re.I):
            kind = earlier_kind
        elif conversation is None and previous_answer.startswith("Which source"):
            kind = "source"
        elif conversation is None and previous_answer.startswith("Which project"):
            kind = "project"
        else:
            return None
    if not projects:
        _save_lookup(conversation)
        return ("No accessible projects were found.", None)
    if project is not None and not Project.objects.filter(
        pk=project.pk, is_active=True, account__is_active=True,
        account__memberships__user=user, account__memberships__is_active=True,
    ).exists():
        _save_lookup(conversation)
        return ("This project is not available to your account.", None)

    selected = project
    if selected is None and len(projects) == 1:
        selected = projects[0]
    if selected is None:
        exact = [p for p in projects if p.name.strip().casefold() == question.strip().casefold()]
        if len(exact) == 1:
            selected = exact[0]
    if selected is None:
        if len(projects) > _MAX_ID_CHOICES:
            _save_lookup(conversation)
            return ("More than 20 projects are available. Open the project in "
                    "the dashboard to select it for Support.", None)
        record_project_scope(conversation, projects)
        _save_lookup(conversation, "project" if kind == "project" else "source_project", projects)
        choices = "\n".join(
            f"{i}. {_safe_label(item.name)} ({_safe_label(item.account.name)})"
            for i, item in enumerate(projects, 1)
        )
        lead = "Which project?" if kind == "project" else "Which project contains the source?"
        return (f"{lead}\n\n{choices}\n\n"
                "Reply with a number, exact unique name, or UUID.", None)
    if kind == "project":
        record_project_scope(conversation, [selected])
        _save_lookup(conversation)
        return _id_result(selected, "project", selected)
    if not settings.WEBHOOK_INGRESS_ENABLED:
        _save_lookup(conversation)
        return ("Incoming connections are not enabled in this environment.", None)
    return _choose_source(selected, conversation, question)


def verified_reply(question, previous_user_question, project, user=None):
    """Return (answer, safe UI action), or None to use documentation/model."""
    text = _normalize_product_words(question).strip()
    if user is not None and getattr(user, "is_authenticated", False):
        billing_reply = verified_read_reply(question, project, user)
        if billing_reply:
            return billing_reply
    earlier_topic = _topic(previous_user_question or "")

    instructions = capability_question(question) or bool(re.search(
        r"\b(?:how|explain|documentation|instructions|guide)\b", text,
    ))
    if not instructions and re.search(r"\b(?:create|add|start)\b.{0,30}\bproject\b", text):
        return (
            "I can help create a project in a workspace you administer. "
            "Open project assistance and choose Create another project, or "
            "choose Create a project from the project picker. "
            "Review the workspace and confirm; no purchase is made.",
            "project_actions" if project is not None else "select_project",
        )
    if not instructions and re.search(
        r"\b(?:send|replay|invite|remove|change|enable|disable|resend|revoke|register|update)\b"
        r".{0,60}\b(?:test event|event|delivery|member|invitation|role|alert|reference|"
        r"payload format|slug)\b", text,
    ):
        missing = _project_required(project)
        if missing:
            return missing
        return (
            "Open Project assistance to choose the permitted action and review its exact effect. "
            "Nothing changes until you confirm. Live test events and manual replay follow "
            "normal admission metering; keys and billing remain read-only.", "project_actions",
        )

    if re.fullmatch(
        r"\s*(?:(?:i )?(?:don\x27t|do not) (?:want|need) (?:a )?|no )"
        r"(?:human(?: support| help| agent)?|real person)[.!? ]*", text,
    ):
        return ("No problem. We can keep troubleshooting here.", None)
    if re.search(
        r"\b(?:human(?:\s+(?:help|support|agent))?|real person|"
        r"talk to (?:a |an )?(?:person|human|agent)|"
        r"someone from support|live agent|"
        r"(?:can|could|would) someone (?:look into|check|investigate) (?:this|it)|"
        r"(?:this|that) (?:isn\x27t|is not) helping)\b", text,
    ):
        return ("I can connect you with the support team. Confirm the ticket offer or "
                "say **Talk to a person**.", "ticket")

    if re.search(
        r"\b(?:refund|chargeback|payment\s+dispute|disputed\s+charge)\b", text,
    ) and re.search(
        r"\b(?:request|need|want|can|help|issue|open|create|submit|process|"
        r"get|start|how)\b", text,
    ):
        return (
            "I can help you submit a refund or payment dispute ticket for human review. "
            "Use the ticket form to describe the dispute, or say "
            "**Talk to a person** to request a human support conversation. "
            "I cannot issue refunds or change billing from chat.",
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
    asks_for_instructions = capability_question(question) or bool(re.match(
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


def dashboard_guidance(question, prior, project):
    """Answer setup questions locally. Never send project settings to inference."""
    from apps.ingress.models import EventRoute

    text = _normalize_product_words(question)
    if prior and _topic(prior[0]) == "connection" and text.strip(".! ") in {
        "stripe", "shopify", "github", "paystack", "custom hmac",
    }:
        return (f"For {question.strip('.! ')}, open Inbound Sources and select that provider. "
                "Compare its ingestion URL with the webhook URL in the provider’s settings. "
                "Check that the signing secret belongs to the same endpoint and environment. "
                "What HTTP status does the provider report for its latest attempt?")
    follow = re.fullmatch(
        r"(?:and )?(?:why|what next|then what|how|where|what now|still not working|"
        r"how (?:do|can|should) i (?:fix|check|do|enable) (?:it|that|this)|"
        r"where (?:do i|can i) (?:go|find it)|tell me more)[?.! ]*", text,
    )
    topics = (
        (r"\b(?:polling|poll stream|consumer groups?)\b", "polling"),
        (r"\b(?:replays?|dlq|auto.replay)\b", "replay"),
        (r"\b(?:sources?|routing|routes?|connections?|incoming|inbound)\b", "source"),
        (r"\b(?:destinations?|receivers?|endpoints?|test studio|test access)\b", "destination"),
        (r"\bprojects?\b", "project"),
    )
    topic = next((name for query in ([*prior] if follow else [text])
                  for pattern, name in topics if re.search(pattern, query, re.I)), None)
    if not topic:
        return None
    if topic == "project" and re.search(r"\b(create|new|add)\b", text):
        return "Open Projects → New Project. Choose a name and check the workspace before saving."
    if project is None:
        return "Select a project in Production so I can check its settings with you."
    endpoints = Endpoint.objects.filter(project=project)
    active = endpoints.filter(is_active=True)
    prefix = f"In {project.name}, "
    if topic == "polling":
        count = active.filter(transport=Endpoint.Transport.POLLING).count()
        return prefix + f"I see {count} active polling destinations. " + (
            "In Destinations, check the consumer group and credential expiry. "
            "If the stream is empty, check the route and whether another consumer holds a lease."
            if count else "Open Destinations → Register Destination and look for Polling."
        ) + (" A 503 means the service could not confirm availability. "
             "Which step fails, setup or reading the stream?")
    if topic == "source":
        sources = IncomingSource.objects.filter(project=project)
        enabled = sources.filter(is_active=True)
        count = enabled.count()
        routes = EventRoute.objects.filter(source__in=enabled, is_active=True).count()
        if not count:
            step = ("Resume the paused source in Inbound Sources." if sources.exists() else
                    "Open Inbound Sources → New Source and select your provider.")
        elif not active.exists():
            step = "You need an active receiver. Check Destinations for a paused or missing one."
        elif not routes:
            step = ("Check for a default destination. If you use rules, open Inbound Sources "
                    "→ Add Connection and select your source and receiver.")
        else:
            step = ("In Inbound Sources, compare the connection’s event filter with the exact "
                    "event type your provider sent. Then check Delivery Inspector.")
        return (prefix + f"{count} of {sources.count()} sources are active, with {routes} "
                f"enabled routing rules. {step} Which provider are you using?")
    if topic == "replay":
        if "auto" in text or (follow and any("auto" in q.lower() for q in prior)):
            opted = sum(e.auto_replay_enabled for e in active)
            return prefix + (
                f"{opted} active destinations have Auto-Replay configured. "
                "Check Destinations → Edit for the receiver’s policy, then DLQ & Auto-Replay "
                "for eligible failures. Is the policy unavailable or did a retry fail?"
            )
        return ("Open DLQ & Auto-Replay and inspect the failed response first. "
                "Fix the receiver before selecting Replay. For bulk replay, select the affected "
                "events together. What response code did you see?")
    if topic == "project":
        return f"Your selected project is {project.name}. What are you trying to configure?"
    count = active.count()
    step = ("Open Destinations → Register Destination and enter your receiver URL."
            if not endpoints.exists() else
            "Open Destinations and resume the intended receiver." if not count else
            "Open Destinations and check the intended receiver’s status. "
            "In Delivery Inspector, open the latest attempt and check the response code.")
    if "test" in text:
        step += (" If test access returns 503 before sending, the receiver has not been tested. "
                 "Use Check again in Test Webhook Studio before troubleshooting its URL.")
    return (prefix + f"{count} of {endpoints.count()} destinations are active. {step} "
            "What status or error do you see?")
