"""Read authoritative rolling source volume without exposing payloads or credentials."""

from datetime import timedelta
from time import monotonic

from django.db.models import Count
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import ValidationError

from apps.events.go_history import GoHistoryUnavailable, _read
from apps.ingress.models import IncomingReceipt

MAX_GO_SOURCES = 100
GO_VOLUME_BUDGET_SECONDS = 5


def _go_source_volume(project, source_ids, *, window_end=None):
    if not source_ids or len(source_ids) > MAX_GO_SOURCES:
        return {}
    params = [("source", source_id) for source_id in source_ids]
    if window_end is not None:
        params.append(("window_end", window_end.isoformat()))
    try:
        data = _read(project, "inbound-source-volume/", params)
    except (GoHistoryUnavailable, ValidationError):
        return {}
    if data.get("project") != str(project.pk) or data.get("coverage_complete") is not True:
        return {}
    if window_end is not None:
        try:
            observed_end = parse_datetime(data.get("window_end", ""))
            observed_start = parse_datetime(data.get("window_start", ""))
        except (TypeError, ValueError):
            return {}
        if observed_end != window_end or observed_start != window_end - timedelta(hours=24):
            return {}
    counts = data.get("counts")
    if not isinstance(counts, dict) or set(counts) - set(source_ids):
        return {}
    if any(type(value) is not int or value < 0 for value in counts.values()):
        return {}
    return {source_id: counts.get(source_id, 0) for source_id in source_ids}


def source_volume_24h(project, sources, *, window_end=None):
    """Return one count per scoped source, or None when measurement is unavailable."""
    sources = [source for source in sources if source.project_id == project.pk]
    if not sources:
        return {}
    end = window_end or timezone.now()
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
    go_counts = {}
    # A ranked inventory may span many pages. Use bounded requests with one
    # window, not independent rolling windows or a silent 100-source cutoff.
    if window_end is not None or len(go_ids) > MAX_GO_SOURCES:
        deadline = monotonic() + GO_VOLUME_BUDGET_SECONDS
        for offset in range(0, len(go_ids), MAX_GO_SOURCES):
            if monotonic() >= deadline:
                break
            go_counts.update(_go_source_volume(
                project, go_ids[offset:offset + MAX_GO_SOURCES], window_end=end,
            ))
    else:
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
