"""Read authoritative rolling source volume without exposing payloads or credentials."""

from datetime import timedelta

from django.db.models import Count
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.events.go_history import GoHistoryUnavailable, _read
from apps.ingress.models import IncomingReceipt

MAX_GO_SOURCES = 100


def _go_source_volume(project, source_ids):
    if not source_ids or len(source_ids) > MAX_GO_SOURCES:
        return {}
    try:
        data = _read(
            project,
            "inbound-source-volume/",
            [("source", source_id) for source_id in source_ids],
        )
    except (GoHistoryUnavailable, ValidationError):
        return {}
    if data.get("project") != str(project.pk) or data.get("coverage_complete") is not True:
        return {}
    counts = data.get("counts")
    if not isinstance(counts, dict) or set(counts) - set(source_ids):
        return {}
    if any(type(value) is not int or value < 0 for value in counts.values()):
        return {}
    return {source_id: counts.get(source_id, 0) for source_id in source_ids}


def source_volume_24h(project, sources):
    """Return one count per scoped source, or None when measurement is unavailable."""
    sources = [source for source in sources if source.project_id == project.pk]
    if not sources:
        return {}
    end = timezone.now()
    legacy_counts = {
        str(row["source_id"]): row["total"]
        for row in IncomingReceipt.objects.filter(
            source__project_id=project.pk,
            source_id__in=[source.pk for source in sources],
            created_at__gte=end - timedelta(hours=24),
            created_at__lt=end,
        )
        .values("source_id")
        .annotate(total=Count("pk"))
        .order_by()
    }
    go_ids = [str(source.pk) for source in sources if source.uses_go]
    go_counts = _go_source_volume(project, go_ids)
    result = {}
    for source in sources:
        source_id = str(source.pk)
        if not source.uses_go:
            result[source_id] = legacy_counts.get(source_id, 0)
        elif legacy_counts.get(source_id, 0):
            # A recent runtime transition may have receipts in both authorities.
            # Do not add or deduplicate across them without migration evidence.
            result[source_id] = None
        else:
            result[source_id] = go_counts.get(source_id)
    return result
