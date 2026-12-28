"""Django's dedicated execute-only client for a trusted Go binding receipt."""

from uuid import UUID

import psycopg
from django.conf import settings
from django.db import DatabaseError, connection, transaction
from psycopg.conninfo import conninfo_to_dict


def _versioned_history(workspace):
    if connection.vendor != "postgresql":
        # Preserve the existing legacy source path in the isolated SQLite
        # control fixtures; a versioned source history still cannot fall back.
        from apps.billing.models import (
            CustomWorkspacePeriod,
            EventPlanFreePeriod,
            EventPlanPurchase,
        )

        return (
            EventPlanPurchase.objects.filter(
                workspace_id=workspace, activated_at__isnull=False,
            ).exists()
            or CustomWorkspacePeriod.objects.filter(
                workspace_id=workspace, starts_at__isnull=False,
            ).exists()
            or EventPlanFreePeriod.objects.filter(workspace_id=workspace).exists()
        )
    from apps.controlplane.go_versioned_project_commission import has_versioned_workspace_history

    return has_versioned_workspace_history(connection, workspace)


def _local_reference_target(workspace, project, *, require_live):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT to_regprocedure('hookstride_data.versioned_reference_owner_target("
            "uuid,uuid,boolean)')",
        )
        if cursor.fetchone()[0] is None:
            return None
        cursor.execute(
            "SELECT hookstride_data.versioned_reference_owner_target(%s,%s,%s)",
            (workspace, project, require_live),
        )
        return cursor.fetchone()[0]


def reference_target(project=None):
    if project is not None:
        try:
            with transaction.atomic():
                if _versioned_history(project.account_id):
                    target = _local_reference_target(
                        project.account_id, project.pk, require_live=True,
                    )
                    # No legacy DSN fallback for a historical versioned workspace.
                    return (None, target) if target is not None else None
        except (DatabaseError, ValueError):
            return None
    dsn = settings.GO_TRUSTED_REFERENCE_DATABASE_URL
    try:
        target = UUID(settings.GO_TRUSTED_REFERENCE_TARGET_ID)
        params = conninfo_to_dict(dsn)
        host = params.get("host", "")
        if (
            not target.int or not host or "," in host or not params.get("dbname")
            or not params.get("user") or not params.get("password")
            or set(params) - {
                "host", "port", "dbname", "user", "password", "sslmode", "sslrootcert",
            }
            or (params.get("sslmode") != "verify-full" and not (
                host in {"127.0.0.1", "::1"} and params.get("sslmode") == "disable"
            ))
        ):
            return None
        return dsn, target
    except (TypeError, ValueError, AttributeError, psycopg.Error):
        return None


def _write_reference(operation, *, workspace, project, source, destination, binding, reference):
    try:
        with transaction.atomic():
            if _versioned_history(workspace):
                target = _local_reference_target(
                    workspace, project, require_live=operation == "publish",
                )
                if target is None:
                    return False
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT hookstride_data.versioned_reference_owner_write("
                        "%s,%s,%s,%s,%s,%s,%s,%s)",
                        (operation,target,workspace,project,source,destination,binding,reference),
                    )
                    return cursor.fetchone() == (True,)
    except (DatabaseError, ValueError):
        return False
    config = reference_target()
    if config is None:
        return False
    dsn, target = config
    try:
        with psycopg.connect(
            dsn, connect_timeout=2, options="-c statement_timeout=1500 -c lock_timeout=1000",
        ) as db:
            statement = {
                "publish": "SELECT hookstride_data.publish_trusted_reference_binding"
                           "(%s,%s,%s,%s,%s,%s,%s)",
                "retire": "SELECT hookstride_data.retire_trusted_reference_binding"
                          "(%s,%s,%s,%s,%s,%s,%s)",
            }[operation]
            receipt = db.execute(
                statement, (target, workspace, project, source, destination, binding, reference),
            ).fetchone()
        # The context has committed before returning a success. A failed commit
        # is retried under the same Django binding UUID and cannot assign it again.
        return receipt is not None and receipt[0] is True
    except (psycopg.Error, ValueError):
        return False


def publish_reference_binding(**scope):
    return _write_reference("publish", **scope)


def retire_reference_binding(**scope):
    return _write_reference("retire", **scope)
