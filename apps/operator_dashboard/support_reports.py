"""Bounded support cohort reporting, not infrastructure monitoring."""

from datetime import timedelta

from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.db.models import Avg, Count, F, Min, Q
from django.utils import timezone
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response

from apps.support.models import SupportTicket

from .desk import StaffOpsView


class ReportUnavailable(APIException):
    status_code = 503
    default_detail = "Support report unavailable."


def seconds(value):
    return round(value.total_seconds(), 1) if value is not None else None


class SupportReportView(StaffOpsView):
    def get(self, request):
        days = request.query_params.get("days", "7")
        if days not in ("1", "7", "30") or len(request.query_params.getlist("days")) > 1:
            raise ValidationError("Choose 1, 7 or 30 days.")
        excluded = settings.HOOKSTRIDE_OPS_TEST_WORKSPACE_IDS
        if excluded is None:
            raise ReportUnavailable
        now = timezone.now()
        start = now - timedelta(days=int(days))
        tickets = SupportTicket.objects.filter(
            created_at__gte=start, created_at__lte=now
        ).exclude(account_id__in=excluded)
        terminal = Q(status__in=("resolved", "closed"))
        try:
            with transaction.atomic():
                if connection.vendor == "postgresql":
                    with connection.cursor() as cursor:
                        cursor.execute("SET LOCAL statement_timeout = '4s'")
                counts = tickets.aggregate(
                    opened=Count("pk"),
                    outstanding=Count("pk", filter=~terminal),
                    resolved=Count("pk", filter=terminal),
                    rated=Count("satisfaction", filter=terminal),
                    satisfaction=Avg("satisfaction", filter=terminal),
                    timed_resolutions=Count("resolution_at", filter=terminal),
                    avg_resolution=Avg(F("resolution_at") - F("created_at"), filter=terminal),
                )
                responses = tickets.annotate(
                    first_reply=Min(
                        "notes__created_at",
                        filter=Q(notes__is_public=True, notes__is_customer=False),
                    )
                ).aggregate(
                    responded=Count("first_reply"),
                    avg_response=Avg(F("first_reply") - F("created_at")),
                )
        except DatabaseError:
            raise ReportUnavailable from None
        return Response({
            "days": int(days), "as_of": now, "start": start,
            **counts, **responses,
            "avg_resolution": seconds(counts["avg_resolution"]),
            "avg_response": seconds(responses["avg_response"]),
            "satisfaction": round(counts["satisfaction"], 2)
            if counts["satisfaction"] is not None else None,
        })
