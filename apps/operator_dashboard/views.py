from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .access import AccessUnavailable, authorized_operator
from .summary import snapshot


@never_cache
@require_GET
def overview(request):
    try:
        allowed = authorized_operator(request.headers.get("X-Hookstride-Operator-Assertion", ""))
    except AccessUnavailable:
        return JsonResponse({"error": "operator_access_unavailable"}, status=503)
    if not allowed:
        return JsonResponse({"error": "operator_access_required"}, status=403)
    # A lightweight authorization probe for the independent Worker health feed.
    # No tenant queries or database transaction are needed for this scope.
    scope = request.GET.get("scope", "overview")
    if scope not in {"overview", "health"} or len(request.GET.getlist("scope")) > 1:
        return JsonResponse({"error": "invalid_scope"}, status=400)
    if scope == "health":
        return JsonResponse({"authorized": True})
    if settings.HOOKSTRIDE_OPS_TEST_WORKSPACE_IDS is None:
        return JsonResponse({"error": "report_unavailable"}, status=503)

    days = request.GET.get("days", "7")
    if days not in {"1", "7", "30"} or len(request.GET.getlist("days")) > 1:
        return JsonResponse({"error": "invalid_period"}, status=400)
    try:
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL statement_timeout = '4s'")
            report = snapshot(int(days), timezone.now())
    except DatabaseError:
        return JsonResponse({"error": "report_unavailable"}, status=503)
    return JsonResponse(report)
