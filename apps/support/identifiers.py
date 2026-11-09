"""Read-only, authorized project and source identifier lookup.

Conversation state only holds optional choices. All selections are reauthorized
against live account membership and source ownership on every message.
"""
import re

from apps.ingress.models import IncomingSource
from apps.webhooks.models import Project

from .conversation_assistance import _safe_label, project_context

ID_RE = re.compile(
    r"\b(?:project|source|sender|connection)(?:[\x27’]s)?[- ]?(?:id|uuid|identifier)\b|"
    r"\b(?:id|uuid)\s+(?:for|of)\s+(?:my\s+)?"
    r"(?:project|source|sender|connection)\b", re.I,
)
VERB_RE = re.compile(
    r"\b(?:what|where|which|find|locate|get|give|copy|show|tell|"
    r"retrieve|share|see|view|provide|need|want|my)\b", re.I,
)
SOURCE_RE = re.compile(r"\b(?:source|sender|connection)\b", re.I)
FOLLOWUP_RE = re.compile(r"\b(?:give|copy|share|send|tell|show|provide|it|the id)\b", re.I)
MAX_CHOICES = 20


def accessible_projects(user):
    if not getattr(user, "is_authenticated", False):
        return []
    return list(Project.objects.filter(
        is_active=True, account__is_active=True,
        account__memberships__user=user,
        account__memberships__is_active=True,
    ).select_related("account").distinct().order_by(
        "name", "account__name", "id"
    )[:MAX_CHOICES + 1])


def choice(text, options):
    value = text.strip().casefold()
    if value.isascii() and value.isdecimal():
        i = int(value)
        return options[i - 1] if 1 <= i <= len(options) else None
    if re.fullmatch(r"[0-9a-f-]{36}", value):
        return next((item for item in options if str(item.pk) == value), None)
    matching = [item for item in options if item.name.casefold() == value]
    return matching[0] if len(matching) == 1 else None


def set_pending(conv, kind, project_id=None, choices=()):
    conv.lookup_context = {
        "kind": kind,
        "choices": [str(item.pk) for item in choices[:MAX_CHOICES]],
    }
    if project_id is not None:
        conv.lookup_context["project_id"] = str(project_id)
    conv.save(update_fields=["lookup_context"])


def clear_pending(conv):
    if conv.lookup_context:
        conv.lookup_context = {}
        conv.save(update_fields=["lookup_context"])


def pending_choice(text, available, offered):
    """The displayed number is bound to its original ID, not new list order."""
    by_id = {str(item.pk): item for item in available}
    offered_ids = [item for item in offered if isinstance(item, str)][:MAX_CHOICES]
    value = text.strip().casefold()
    if value.isascii() and value.isdecimal():
        number = int(value)
        if not 1 <= number <= len(offered_ids):
            return None
        return by_id.get(offered_ids[number - 1])
    return choice(text, [by_id[item] for item in offered_ids if item in by_id])


def sources_reply(project, conv):
    sources = list(IncomingSource.objects.filter(project=project).order_by(
        "name", "id"
    )[:MAX_CHOICES + 1])
    if not sources:
        clear_pending(conv)
        return f"No incoming sources are configured in {project_context(project)}."
    if len(sources) > MAX_CHOICES:
        clear_pending(conv)
        return "Open Connections to select a source; too many are configured to list here."
    if len(sources) == 1:
        clear_pending(conv)
        return (
            f"**Source ID:** {sources[0].pk} "
            f"({_safe_label(sources[0].name)}) in {project_context(project)}."
        )
    set_pending(conv, "source_choice", project.pk, sources)
    names = "\n".join(
        f"{i}. {_safe_label(item.name)}" for i, item in enumerate(sources, 1)
    )
    return (
        f"Which incoming source in {project_context(project)}?\n\n"
        + names + "\n\nReply with its number or exact name."
    )


def identifier_reply(question, earlier, user, project, conv):
    """Return a checked ID response or None to continue normal support."""
    state = conv.lookup_context if isinstance(conv.lookup_context, dict) else {}
    text = question.strip()
    if state and len(text) <= 120:
        if state.get("kind") in {"project_choice", "project_for_source"}:
            projects = accessible_projects(user)
            selected = pending_choice(text, projects, state.get("choices", []))
            if selected:
                if project and project.pk != selected.pk:
                    clear_pending(conv)
                    return "Open that project in the dashboard to check its ID."
                if state["kind"] == "project_choice":
                    clear_pending(conv)
                    return f"**Project ID:** {selected.pk} ({project_context(selected)})."
                return sources_reply(selected, conv)
            if re.fullmatch(r"\d{1,3}", text):
                return f"Select a project number from 1 to {len(projects)}."
        if state.get("kind") == "source_choice":
            selected_project = next(
                (p for p in accessible_projects(user)
                 if str(p.pk) == state.get("project_id")), None,
            )
            if selected_project and (project is None or project.pk == selected_project.pk):
                sources = list(IncomingSource.objects.filter(
                    project=selected_project
                ).order_by("name", "id")[:MAX_CHOICES + 1])
                selected_source = pending_choice(text, sources, state.get("choices", []))
                if selected_source:
                    clear_pending(conv)
                    return (
                        f"**Source ID:** {selected_source.pk} "
                        f"({_safe_label(selected_source.name)}) in "
                        f"{project_context(selected_project)}."
                    )
                if re.fullmatch(r"\d{1,3}", text):
                    return f"Select a source number from 1 to {len(sources)}."
            else:
                clear_pending(conv)
                return "That project is no longer accessible to your account."

    kind = None
    if ID_RE.search(text) and VERB_RE.search(text):
        kind = "source" if SOURCE_RE.search(text) else "project"
    elif ID_RE.search(earlier or "") and FOLLOWUP_RE.search(text):
        kind = "source" if SOURCE_RE.search(earlier) else "project"
    if kind is None:
        clear_pending(conv)
        return None
    if not getattr(user, "is_authenticated", False):
        clear_pending(conv)
        return (
            "Sign in to Hookstride to have Support retrieve your ID. "
            "For a Project ID, open Dashboard and use Copy ID on the project. "
            "For a Source ID, open the project's Connections page and use Copy ID. "
            "Signing secrets remain private."
        )
    if project is not None:
        clear_pending(conv)
        if kind == "project":
            return f"**Project ID:** {project.pk} ({project_context(project)})."
        return sources_reply(project, conv)
    projects = accessible_projects(user)
    if not projects:
        clear_pending(conv)
        return "You have no accessible projects."
    if len(projects) > MAX_CHOICES:
        clear_pending(conv)
        return "Open the project you want in Dashboard, then ask again."
    if len(projects) == 1:
        clear_pending(conv)
        if kind == "project":
            return f"**Project ID:** {projects[0].pk} ({project_context(projects[0])})."
        return sources_reply(projects[0], conv)
    set_pending(conv, "project_for_source" if kind == "source" else "project_choice", choices=projects)
    names = "\n".join(
        f"{i}. {_safe_label(item.name)} ({_safe_label(item.account.name)})"
        for i, item in enumerate(projects, 1)
    )
    return "Which project?\n\n" + names + "\n\nReply with its number or exact name."
