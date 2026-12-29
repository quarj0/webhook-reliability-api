"""Read-only legacy plan allowance with a freshly scoped Go usage receipt."""
from django.db import connection, transaction
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.billing.go_allowance_observation import observe_current_workspace
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.events import go_history
from apps.events.dashboard_v3_scope import current_scope, revalidate_scope
from apps.webhooks.allowances import usage_snapshot
from apps.webhooks.usage import current_period_start


class ProjectAllowanceView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        if request.query_params:
            raise ValidationError("Unexpected allowance query filter.")
        # Exact source read snapshot, never create usage/month/grant rows.
        with transaction.atomic():
            if connection.vendor == "postgresql" and len(connection.atomic_blocks) == 1:
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                    cursor.execute("SET LOCAL statement_timeout='3s'")
            project, member = current_scope(request, project_id)
            period = current_period_start()
            receipt, complete, basis = observe_current_workspace(project, period)
            snapshot = usage_snapshot(
                project, observation=receipt, observation_complete=complete,
                observation_basis=basis, observation_period=period,
            )
        current, _ = revalidate_scope(request, project, member)
        if current_period_start() != period:
            raise go_history.GoHistoryUnavailable
        _, _, current_basis = observe_current_workspace(current, period, read_target=False)
        if current_basis != basis:
            raise go_history.GoHistoryUnavailable
        return Response({
            "project": str(project.pk), "workspace": str(project.account_id),
            "environment": project.environment, "allowance": snapshot,
        }, headers={"Cache-Control": "private, no-store"})
