"""Bounded production queue inventory with a single current owner per project."""

from uuid import UUID

from django.conf import settings
from django.db import connection
from django.db.models import Case, Count, JSONField, Min, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Coalesce, JSONObject
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import ValidationError

from apps.support.api import redact_stored_text
from apps.webhooks.models import Event, Project

from .go_diagnostics import HistoryUnavailable

_PAGE_SIZE = 25


def queue_inventory(request):
    raw_cursor = request.query_params.get("after")
    after = None
    if raw_cursor is not None:
        try:
            after = UUID(raw_cursor)
            if str(after) != raw_cursor:
                raise ValueError
        except (AttributeError, TypeError, ValueError):
            raise ValidationError({"after": "Invalid project cursor."}) from None
    if len(request.query_params.getlist("after")) > 1:
        raise ValidationError({"after": "Specify only one project cursor."})
    if {"project", "destination", "page"} & request.query_params.keys():
        raise ValidationError("Queue inventory accepts only its project cursor.")

    go_authority = Q(django_admission_epoch__isnull=False)
    if pilot := settings.GO_DASHBOARD_PROJECT_ID:
        try:
            go_authority |= Q(pk=UUID(pilot))
        except ValueError:
            raise HistoryUnavailable from None

    observed = timezone.now()
    pending = Q(status=Event.Status.PENDING)
    delivering = Q(status=Event.Status.DELIVERING)
    due = pending & (Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=observed))
    grouped_queue = (
        Event.objects.filter(pending | delivering, endpoint__project_id=OuterRef("pk"))
        .order_by()
        .values("endpoint__project_id")
        .annotate(
            due_count=Count("pk", filter=due),
            scheduled_count=Count("pk", filter=pending & Q(next_attempt_at__gt=observed)),
            delivering_count=Count("pk", filter=delivering),
            oldest_due_at=Min(Coalesce("next_attempt_at", "created_at"), filter=due),
            expired_count=Count(
                "pk",
                filter=delivering & (
                    Q(delivery_lease_until__isnull=True) | Q(delivery_lease_until__lte=observed)
                ),
            ),
        )
        .annotate(data=JSONObject(
            due="due_count",
            scheduled="scheduled_count",
            delivering="delivering_count",
            expired="expired_count",
            oldest_due_at="oldest_due_at",
        ))
        .values("data")[:1]
    )
    # Authority and queue are read in the same database statement. CASE is
    # lazy: a Go-owned project never reads its retired Django queue.
    projects = Project.objects.filter(environment=Project.Environment.PRODUCTION).order_by("pk")
    if after is not None:
        projects = projects.filter(pk__gt=after)
    rows = list(
        projects.annotate(
            owned_by_go=Case(When(go_authority, then=True), default=False),
            queue_snapshot=Case(
                When(go_authority, then=Value(None)),
                default=Subquery(grouped_queue, output_field=JSONField()),
                output_field=JSONField(),
            ),
        )
        .values("pk", "name", "account__name", "is_active", "owned_by_go", "queue_snapshot")[
            :_PAGE_SIZE + 1
        ]
    )
    result = []
    for row in rows[:_PAGE_SIZE]:
        is_go = row["owned_by_go"]
        queue = None
        if not is_go:
            queue = row["queue_snapshot"] or {
                "due": 0, "scheduled": 0, "delivering": 0, "expired": 0,
            }
            oldest_text = queue.pop("oldest_due_at", None)
            oldest = parse_datetime(oldest_text) if oldest_text else None
            # PostgreSQL JSON includes an offset; SQLite returns database-local text.
            if oldest is not None and timezone.is_naive(oldest) and timezone.is_aware(observed):
                oldest = timezone.make_aware(oldest, connection.timezone)
            queue["oldest_due_seconds"] = (
                max(0, int((observed - oldest).total_seconds())) if oldest is not None else None
            )
        result.append({
            "projectId": str(row["pk"]),
            "projectName": redact_stored_text(row["name"]),
            "workspaceName": redact_stored_text(row["account__name"]),
            "active": row["is_active"],
            "owner": "go" if is_go else "django",
            "queue": queue,
        })
    return {
        "scope": "project_inventory_page",
        "as_of": observed,
        "coverage": {"django": "observed", "go": "project_lookup_required"},
        "projects": result,
        "next": result[-1]["projectId"] if len(rows) > _PAGE_SIZE else None,
    }
