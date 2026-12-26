"""Bounded, read-only diagnostics for the authoritative legacy Django runtime."""

from datetime import UTC, datetime, time, timedelta
from uuid import UUID

from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.db.models import Count, Min, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.support.diagnostics import classify_delivery_attempt
from apps.webhooks.models import DeliveryAttempt, Event, Project

from .desk import StaffOpsView, page

_LIMIT = 100000


def _bounded(events):
    return Event.objects.filter(pk__in=Subquery(events.order_by().values("pk")[:_LIMIT + 1]))


def _legacy_events():
    projects = Project.objects.filter(
        environment=Project.Environment.PRODUCTION, django_admission_epoch__isnull=True,
    )
    if settings.GO_DASHBOARD_PROJECT_ID:
        projects = projects.exclude(pk=UUID(settings.GO_DASHBOARD_PROJECT_ID))
    return Event.objects.filter(endpoint__project__in=projects)


def _queue(events, now):
    pending = Q(status=Event.Status.PENDING)
    due = pending & (Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
    delivering = Q(status=Event.Status.DELIVERING)
    work = _bounded(events.filter(pending | delivering)).aggregate(
        sampled=Count("pk"),
        due=Count("pk", filter=due),
        scheduled=Count("pk", filter=pending & ~due),
        delivering=Count("pk", filter=delivering),
        expired=Count(
            "pk", filter=delivering
            & (Q(delivery_lease_until__isnull=True) | Q(delivery_lease_until__lte=now)),
        ),
        oldest=Min(Coalesce("next_attempt_at", "created_at"), filter=due),
    )
    oldest = work.pop("oldest")
    if work.pop("sampled") > _LIMIT:
        return None, _LIMIT + 1
    return {
        **work,
        "oldest_due_seconds": max(0, int((now - oldest).total_seconds())) if oldest else None,
    }, None


class OpsLegacyDeliveryView(StaffOpsView):
    """Same dedicated Access assertion + unique active staff + rate limit as the desk."""

    def get(self, request):
        query = request.query_params
        if set(query) - {"days", "page"} or any(len(query.getlist(key)) != 1 for key in query):
            raise ValidationError("Invalid report filters.")
        days = query.get("days", "7")
        if days not in {"1", "7", "30"}:
            raise ValidationError("Invalid report period.")
        raw_page = query.get("page", "1")
        if (not raw_page.isascii() or not raw_page.isdecimal() or len(raw_page) > 4
                or not 1 <= int(raw_page) <= 1000):
            raise ValidationError("Invalid report page.")
        days = int(days)
        now = timezone.now().astimezone(UTC)
        start = datetime.combine(now.date() - timedelta(days=days - 1), time.min, UTC)
        try:
            with transaction.atomic():
                if connection.vendor == "postgresql":
                    with connection.cursor() as cursor:
                        # Count, queue and page must observe one authority snapshot,
                        # even if a project is handed off concurrently.
                        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                        cursor.execute("SET LOCAL statement_timeout = '4s'")
                events = _legacy_events()
                queue, queue_bound = _queue(events, now)
                failures = events.filter(status=Event.Status.FAILED, created_at__range=(start, now))
                count = _bounded(failures).count()
                latest = DeliveryAttempt.objects.filter(event_id=OuterRef("pk")).order_by(
                    "-attempt_number",
                )
                rows, next_page = page(
                    failures.annotate(
                        failure_at=Subquery(latest.values("created_at")[:1]),
                        http_status=Subquery(latest.values("status_code")[:1]),
                    ).order_by("-created_at", "-pk").values(
                        "id", "endpoint_id", "endpoint__project_id",
                        "endpoint__project__account_id", "attempt_count", "failure_at",
                        "http_status", "last_error",
                    ),
                    request,
                )
                details = []
                for row in rows:
                    code = row["http_status"]
                    if type(code) is not int or not 100 <= code <= 599:
                        code = None
                    details.append({
                        "eventId": str(row["id"]),
                        "workspaceId": str(row["endpoint__project__account_id"]),
                        "projectId": str(row["endpoint__project_id"]),
                        "destinationId": str(row["endpoint_id"]),
                        "attempts": row["attempt_count"],
                        "httpStatus": code,
                        "lastAttemptAt": row["failure_at"],
                        "failure": classify_delivery_attempt(code, row["last_error"]),
                    })
        except (DatabaseError, ValueError, TypeError):
            return Response({"detail": "Legacy delivery diagnostics unavailable."}, status=503)
        return Response({
            "days": days, "start": start, "as_of": now, "window_basis": "accepted_at",
            "coverage": "legacy_django_production_excluding_go_handoffs",
            "go": {"available": False, "report": None},
            "queue": queue, "queue_lower_bound": queue_bound,
            "failed_count": count if count <= _LIMIT else None,
            "failed_count_lower_bound": _LIMIT + 1 if count > _LIMIT else None,
            "failed_deliveries": details, "next_page": next_page if int(raw_page) < 1000 else None,
        })
