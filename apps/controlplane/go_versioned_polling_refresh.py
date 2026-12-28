"""Dedicated exact post-roster versioned polling publisher, no legacy fallback."""

from django.db import connection
from psycopg import Error

from apps.billing.go_escrow import GoEscrowConflict
from apps.controlplane.go_versioned_project_commission import _database_identity
from apps.webhooks.models import Project


def publish_versioned_workspace_polling(target, publisher, workspace_id, *, expected_target_id):
    """Publish exact committed generations via a distinct physical TLS connection.

    The restricted SQL derives active polling endpoints and paid/historical
    scope itself. A missing authority never opens new admission. No source
    transaction is held across the separate publisher connection.
    """
    with target.cursor() as cursor:
        identity = _database_identity(cursor)
        cursor.execute(
            """SELECT runtime_manifest_digest FROM hookstride_data.versioned_billing_connection_pin
               WHERE singleton AND target_id=%s AND commissioning_until>clock_timestamp()""",
            (expected_target_id,),
        )
        pin = cursor.fetchone()
    with connection.cursor() as cursor:
        if (
            _database_identity(cursor) != identity
            or identity[-1] != str(expected_target_id)
            or pin is None
        ):
            raise GoEscrowConflict("Exact same-database polling authority unavailable.")
    with publisher.cursor() as cursor:
        cursor.execute(
            "SELECT target_id FROM hookstride_data.versioned_billing_connection_identity()"
        )
        if cursor.fetchone() != (expected_target_id,):
            raise GoEscrowConflict("Exact versioned polling publisher identity unavailable.")
    refreshed = 0
    last = None
    while True:
        projects = Project.objects.filter(
            account_id=workspace_id,
            account__is_active=True,
            is_active=True,
            environment=Project.Environment.PRODUCTION,
        )
        if last is not None:
            projects = projects.filter(pk__gt=last)
        batch = list(projects.order_by("pk").values_list("pk", flat=True)[:50])
        if not batch:
            return refreshed
        for project_id in batch:
            with target.transaction(), target.cursor() as cursor:
                cursor.execute(
                    """SELECT p.config_generation FROM hookstride_data.projects p
                       JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
                       WHERE p.id=%s AND b.workspace_id=%s AND p.active
                         AND p.versioned_billing_target_id=%s AND p.versioned_delivery_target_id=%s
                         AND p.config_expires_at>clock_timestamp()
                         AND hookstride_data.versioned_delivery_configuration_fresh(p.id,false)""",
                    (project_id, workspace_id, expected_target_id, expected_target_id),
                )
                generation = cursor.fetchone()
            if generation is None:
                continue
            try:
                with publisher.transaction(), publisher.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout='2s'")
                    cursor.execute("SET LOCAL statement_timeout='3s'")
                    cursor.execute(
                        """SELECT hookstride_data.publish_versioned_polling_projection(
                           %s,%s,%s,%s)""",
                        (expected_target_id, pin[0], project_id, generation[0]),
                    )
                    refreshed += int(cursor.fetchone() == (True,))
            except Error as exc:
                if exc.sqlstate not in {"HSB02", "55P03", "57014"}:
                    raise
        last = batch[-1]
