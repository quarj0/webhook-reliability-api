"""Independent, explicitly source-covered Ops aggregate; no cross-source sum."""

import hashlib
import os
from datetime import UTC, datetime, time, timedelta
from uuid import UUID

import psycopg
from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.db.models import Count, Min, Q, Subquery
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from psycopg.conninfo import conninfo_to_dict

from apps.webhooks.models import Event, Project

from .access import AccessUnavailable, authorized_operator
from .go_diagnostics import HistoryUnavailable, integer, timestamp

_LIMIT = 100000
OPS_READER_FUNCTION_SHA256 = "76787cc0cecce8be47ea5b4c441ed594da90ed93cc44d033f5cdf8827b9f1650"
_STATES = (
    "pending",
    "delivering",
    "delivered",
    "failed",
    "held_for_credits",
    "expired_for_credits",
)
_QUEUE = ("due", "scheduled", "delivering", "expired")


def _reader_setting(name):
    # Separate protected API-only credential. Do not change global settings or
    # give a background runtime the restricted operator reader.
    return getattr(settings, name, os.environ.get(name, "")).strip()


def _canonical_target():
    value = _reader_setting("HOOKSTRIDE_OPS_GO_FLEET_EXPECTED_TARGET_ID")
    target = UUID(value)
    if str(target) != value or not target.int:
        raise ValueError
    return target


def read_go(days, excluded):
    try:
        target = _canonical_target()
        dsn = _reader_setting("HOOKSTRIDE_OPS_GO_FLEET_READ_DSN")
        parameters = conninfo_to_dict(dsn)
        if (
            set(parameters) - {"host", "port", "dbname", "user", "password", "sslmode",
                               "sslrootcert", "channel_binding"}
            or parameters.get("user") != "hookstride_ops_fleet_reader"
            or not all(parameters.get(key) for key in ("host", "port", "dbname", "password"))
            or not parameters["port"].isascii() or not parameters["port"].isdecimal()
            or not 1 <= int(parameters["port"]) <= 65535
            or "," in parameters["host"] or parameters["host"].startswith("/")
            or any(os.environ.get(key) for key in (
                "PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGOPTIONS",
            ))
            or parameters.get("sslmode") != "verify-full"
            or not parameters.get("sslrootcert")
            or parameters.get("channel_binding") != "require"
        ):
            raise ValueError
        with psycopg.connect(**parameters, connect_timeout=3, options="") as db:
            db.execute("SET TRANSACTION READ ONLY")
            db.execute("SET LOCAL statement_timeout = '2000ms'")
            db.execute("SET LOCAL search_path = pg_catalog")
            identity = db.execute(
                "SELECT session_user,current_user,current_database(),ssl "
                "FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()"
            ).fetchone()
            if identity != (
                "hookstride_ops_fleet_reader", "hookstride_ops_fleet_reader",
                parameters["dbname"], True,
            ):
                raise HistoryUnavailable
            # Exact reviewed PostgreSQL rendering; a replaced definer must
            # never silently become a trusted reporting authority.
            catalog = db.execute(
                """
                SELECT pg_get_functiondef(p.oid),p.prosecdef,p.proconfig,p.proowner=n.nspowner
                FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                WHERE p.oid=
                    'hookstride_ops.ops_fleet_aggregate_v2(uuid,integer,uuid[])'::regprocedure
                """
            ).fetchone()
            if (
                catalog is None or catalog[1:] != (True, ["search_path=pg_catalog"], True)
                or hashlib.sha256(catalog[0].encode()).hexdigest() != OPS_READER_FUNCTION_SHA256
            ):
                raise HistoryUnavailable
            row = db.execute(
                "SELECT hookstride_ops.ops_fleet_aggregate_v2(%s::uuid,%s::integer,%s::uuid[])",
                (target, days, list(excluded)),
            ).fetchone()
            if row is None:
                raise HistoryUnavailable
            return validate_go(row[0], target, days)
    except psycopg.Error, ValueError, TypeError, KeyError, AttributeError:
        raise HistoryUnavailable from None


def _window(now, days):
    return datetime.combine(now.astimezone(UTC).date() - timedelta(days=days - 1), time.min, UTC)


def _counts(value, names):
    if not isinstance(value, dict) or set(value) != set(names):
        raise HistoryUnavailable
    result = {name: integer(value[name], _LIMIT) for name in names}
    if None in result.values():
        raise HistoryUnavailable
    return result


def _history(value, bound):
    if value is None and type(bound) is int and bound == _LIMIT + 1:
        return None, bound
    if bound is not None:
        raise HistoryUnavailable
    counts = _counts(value, ("accepted", *_STATES, "other"))
    if counts["accepted"] != sum(counts[k] for k in (*_STATES, "other")):
        raise HistoryUnavailable
    return counts, None


def _queue(value, bound):
    if value is None and type(bound) is int and bound == _LIMIT + 1:
        return None, bound
    if (
        bound is not None
        or not isinstance(value, dict)
        or set(value) != {*_QUEUE, "oldest_due_seconds"}
    ):
        raise HistoryUnavailable
    counts = _counts({k: value[k] for k in _QUEUE}, _QUEUE)
    age = integer(value["oldest_due_seconds"])
    if (
        counts["expired"] > counts["delivering"]
        or sum(counts[k] for k in ("due", "scheduled", "delivering")) > _LIMIT
        or (value["oldest_due_seconds"] is None) != (counts["due"] == 0)
        or (counts["due"] > 0 and age is None)
    ):
        raise HistoryUnavailable
    return {**counts, "oldest_due_seconds": age}, None


def validate_go(row, target, days):
    try:
        if (
            not isinstance(row, dict)
            or set(row) != {
                "contractVersion", "target", "days", "coverage", "asOf", "start",
                "projects", "activeProductionOutsideCoverage", "history",
                "historyLowerBound", "queue", "queueLowerBound",
            }
            or type(row["contractVersion"]) is not int
            or row["contractVersion"] != 2
            or row["target"] != str(target)
            or type(row["days"]) is not int
            or row["days"] != days
            or row["coverage"] != "active_commissioned_production_projects"
        ):
            raise HistoryUnavailable
        observed = timestamp(row["asOf"])
        start = timestamp(row["start"])
        if observed is None or start is None or start != _window(observed, days):
            raise HistoryUnavailable
        if abs((timezone.now() - observed).total_seconds()) > 60:
            raise HistoryUnavailable
        projects = integer(row["projects"])
        outside = integer(row["activeProductionOutsideCoverage"])
        if projects is None or outside is None:
            raise HistoryUnavailable
        history, history_bound = _history(row["history"], row["historyLowerBound"])
        queue, queue_bound = _queue(row["queue"], row["queueLowerBound"])
        if projects == 0 and (
            (history and history["accepted"])
            or (queue and any(queue[k] for k in _QUEUE))
            or history_bound
            or queue_bound
        ):
            raise HistoryUnavailable
        return {
            "coverage": row["coverage"],
            "as_of": observed,
            "start": start,
            "projects": projects,
            "active_production_outside_coverage": outside,
            "history": history,
            "history_lower_bound": history_bound,
            "queue": queue,
            "queue_lower_bound": queue_bound,
        }
    except KeyError, ValueError, TypeError, AttributeError:
        raise HistoryUnavailable from None


def _bounded(query):
    selected = query.order_by().values("pk")[: _LIMIT + 1]
    return Event.objects.filter(pk__in=Subquery(selected))


def read_django(now, days, excluded):
    # Legacy-authoritative projects only; handoff historical copies are not
    # summed against current Go history (including old dashboard pilot).
    projects = Project.objects.filter(
        environment=Project.Environment.PRODUCTION, django_admission_epoch__isnull=True
    )
    if settings.GO_DASHBOARD_PROJECT_ID:
        projects = projects.exclude(pk=UUID(settings.GO_DASHBOARD_PROJECT_ID))
    event_rows = Event.objects.filter(endpoint__project__in=projects)
    start = _window(now, days)
    history_rows = _bounded(
        event_rows.filter(created_at__range=(start, now)).exclude(
            endpoint__project__account_id__in=excluded
        )
    )
    states = history_rows.order_by().values("status").annotate(total=Count("pk"))
    totals = {row["status"]: row["total"] for row in states}
    count = sum(totals.values())
    history = (
        None
        if count > _LIMIT
        else {
            "accepted": count,
            **{key: totals.get(key, 0) for key in _STATES},
            "other": count - sum(totals.get(key, 0) for key in _STATES),
        }
    )
    pending = Q(status=Event.Status.PENDING)
    due = pending & (Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
    delivering = Q(status=Event.Status.DELIVERING)
    work = _bounded(event_rows.filter(pending | delivering)).aggregate(
        sampled=Count("pk"),
        due=Count("pk", filter=due),
        scheduled=Count("pk", filter=pending & ~due),
        delivering=Count("pk", filter=delivering),
        expired=Count(
            "pk",
            filter=delivering
            & (Q(delivery_lease_until__isnull=True) | Q(delivery_lease_until__lte=now)),
        ),
        oldest=Min(Coalesce("next_attempt_at", "created_at"), filter=due),
    )
    oldest = work.pop("oldest")
    sample = work.pop("sampled")
    queue = (
        None
        if sample > _LIMIT
        else {
            **work,
            "oldest_due_seconds": max(0, int((now - oldest).total_seconds())) if oldest else None,
        }
    )
    return {
        "coverage": "legacy_django_production_projects_excluding_handoffs",
        "as_of": now,
        "start": start,
        "history": history,
        "history_lower_bound": _LIMIT + 1 if history is None else None,
        "queue": queue,
        "queue_lower_bound": _LIMIT + 1 if queue is None else None,
    }


@never_cache
@require_GET
def aggregate(request):
    try:
        allowed = authorized_operator(request.headers.get("X-Hookstride-Operator-Assertion", ""))
    except AccessUnavailable:
        return JsonResponse({"error": "operator_access_unavailable"}, status=503)
    if not allowed:
        return JsonResponse({"error": "operator_access_required"}, status=403)
    days = request.GET.get("days", "7")
    if (
        set(request.GET) - {"days"}
        or len(request.GET.getlist("days")) > 1
        or days not in {"1", "7", "30"}
    ):
        return JsonResponse({"error": "invalid_period"}, status=400)
    excluded = settings.HOOKSTRIDE_OPS_TEST_WORKSPACE_IDS
    if excluded is None or len(excluded) > 1000:
        return JsonResponse({"error": "report_unavailable"}, status=503)
    days = int(days)
    try:
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                    cursor.execute("SET LOCAL statement_timeout = '4s'")
            django = read_django(timezone.now(), days, excluded)
    except DatabaseError, ValueError, TypeError:
        django = None
    try:
        go = read_go(days, excluded)
    except HistoryUnavailable:
        go = None
    return JsonResponse(
        {
            "contract_version": 2,
            "days": days,
            "test_workspaces_excluded": len(excluded),
            "combined_totals": None,
            "sources": {
                "django": {"available": django is not None, "report": django},
                "go": {"available": go is not None, "report": go},
            },
        },
        status=200 if django is not None or go is not None else 503,
    )
