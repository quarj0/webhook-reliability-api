"""Explicit read-only provider coverage for the Ops incident page."""

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import serializers
from rest_framework.exceptions import APIException, NotFound
from rest_framework.response import Response

from apps.support.api import redact_stored_text

from . import status_provider_read
from .desk import StaffOpsView
from .models import OpsStatusPublication
from .status_provider import _id


class ReportsUnavailable(APIException):
    status_code = 503
    default_detail = "Better Stack reports are unavailable."


def _timestamp(value, *, optional=False):
    if value is None and optional:
        return None
    if not isinstance(value, str) or len(value) > 64:
        raise ReportsUnavailable
    try:
        date = parse_datetime(value)
    except ValueError:
        raise ReportsUnavailable from None
    if date is None or timezone.is_naive(date):
        raise ReportsUnavailable
    return date


def _text(value, *, limit):
    if not isinstance(value, str):
        raise ReportsUnavailable
    return redact_stored_text(value)[:limit]


def _display(report, *, updates=(), updates_truncated=None):
    attrs = report["attributes"]
    report_type = attrs.get("report_type")
    if report_type not in ("manual", "maintenance", "automatic"):
        raise ReportsUnavailable
    starts_at = _timestamp(attrs.get("starts_at"))
    ends_at = _timestamp(attrs.get("ends_at"), optional=True)
    result = {
        "id": "betterstack-" + report["id"],
        "providerReference": report["id"],
        "title": _text(attrs.get("title"), limit=160),
        "source": "betterstack",
        "reportType": report_type,
        "publishedToStatusPage": True,
        "startedAt": starts_at,
        "endedAt": ends_at,
        # Better Stack reports impact, not Hookstride's operational severity or
        # the internal investigation status. Preserve the provider vocabulary.
        "providerImpact": attrs.get("aggregate_state"),
        "severity": None,
        "component": None,
        "updates": [
            {
                "id": "betterstack-" + update["id"],
                "time": _timestamp(update["attributes"].get("published_at")),
                "message": _text(update["attributes"].get("message"), limit=2000),
                "actor": "Better Stack",
            }
            for update in updates
        ],
        "updatesTruncated": updates_truncated,
    }
    if result["providerImpact"] not in ("downtime", "degraded", "resolved", "maintenance"):
        raise ReportsUnavailable
    if report_type == "maintenance":
        now = timezone.now()
        result.update(
            windowStart=starts_at, windowEnd=ends_at,
            status=("completed" if ends_at and ends_at <= now else
                    "scheduled" if starts_at > now else "in_progress"),
        )
    else:
        result["status"] = "resolved" if result["providerImpact"] == "resolved" else None
    return result


class OpsExternalStatusReportsView(StaffOpsView):
    def get(self, request):
        page = serializers.IntegerField(min_value=1, max_value=1000).run_validation(
            request.query_params.get("page", "1")
        )
        try:
            page_id, reports, next_page = status_provider_read.list_reports(page)
        except status_provider_read.ReportsUnavailable:
            raise ReportsUnavailable from None
        # Local Ops publications already appear in the private feed. Do not
        # show them twice when the UI combines the feeds.
        local_ids = set(OpsStatusPublication.objects.filter(
            page_id=page_id, report_id__in=[report["id"] for report in reports],
            state=OpsStatusPublication.State.CONFIRMED,
        ).values_list("report_id", flat=True))
        rows = [_display(report) for report in reports if report["id"] not in local_ids]
        return Response({
            "incidents": [row for row in rows if row["reportType"] != "maintenance"],
            "maintenance": [row for row in rows if row["reportType"] == "maintenance"],
            "next_page": next_page,
        })


class OpsExternalStatusReportView(StaffOpsView):
    def get(self, request, report_id):
        if not _id(report_id):
            raise NotFound("Report not found.")
        try:
            report, updates, truncated = status_provider_read.get_report(report_id)
        except status_provider_read.ReportsUnavailable:
            raise ReportsUnavailable from None
        return Response(_display(report, updates=updates, updates_truncated=truncated))
