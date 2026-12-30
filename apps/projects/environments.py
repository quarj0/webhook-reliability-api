"""Boundaries for legacy accounting until separate execution budgets exist."""

from rest_framework.exceptions import PermissionDenied

from apps.webhooks.models import Project


def require_production_accounting(project):
    """Reject unsupported environments before resolving or mutating paid balances."""
    if project.environment != Project.Environment.PRODUCTION:
        raise PermissionDenied({
            "detail": "Independent accounting for this execution environment is unavailable.",
            "code": "PROJECT_ENVIRONMENT_ACCOUNTING_UNAVAILABLE",
        })
