"""Independent post-roster publication of owner-prepared encrypted mTLS material."""

from django.db import connection
from psycopg import Error

from apps.billing.go_escrow import GoEscrowConflict
from apps.controlplane.go_versioned_project_commission import _database_identity
from apps.webhooks.models import Project


def publish_versioned_workspace_inbound_mtls(
    target, publisher, workspace_id, *, expected_target_id,
):
    """Separate client mTLS audience; publisher sees no raw token or private key."""
    return _publish_versioned_workspace(
        target, publisher, workspace_id, expected_target_id, inbound=True,
    )


def publish_versioned_workspace_mtls(target, publisher, workspace_id, *, expected_target_id):
    """Use the actual restricted TLS role; no source locks retained over I/O."""
    return _publish_versioned_workspace(
        target, publisher, workspace_id, expected_target_id, inbound=False,
    )


def _publish_versioned_workspace(target, publisher, workspace_id, expected_target_id, *, inbound):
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
            raise GoEscrowConflict("Exact same-database mTLS authority unavailable.")
    with publisher.cursor() as cursor:
        cursor.execute(
            "SELECT target_id FROM hookstride_data.versioned_billing_connection_identity()"
        )
        if cursor.fetchone() != (expected_target_id,):
            raise GoEscrowConflict("Exact versioned mTLS publisher identity unavailable.")
        if inbound:
            cursor.execute(
                """SELECT target_id,runtime_manifest_digest
                   FROM hookstride_data.versioned_mtls_inbound_role_state(
                     'mtls_inbound_publisher')"""
            )
            if cursor.fetchone() != (expected_target_id, pin[0]):
                raise GoEscrowConflict("Exact inbound mTLS publisher identity unavailable.")
    last = None
    published = 0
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
            return published
        for project_id in batch:
            with target.transaction(), target.cursor() as cursor:
                condition = (
                    """EXISTS(SELECT FROM public.destinations_inboundmtlscredential c
                             WHERE c.project_id=p.id AND c.account_id=b.workspace_id)
                         OR EXISTS(SELECT FROM hookstride_data.versioned_mtls_inbound_binding r
                               WHERE r.project_id=p.id AND r.workspace_id=b.workspace_id)"""
                    if inbound
                    else """EXISTS(SELECT FROM
                             hookstride_data.versioned_mtls_delivery_preparation stage
                           WHERE stage.project_id=p.id
                             AND stage.config_generation=p.config_generation)"""
                )
                cursor.execute(
                    """SELECT p.config_generation FROM hookstride_data.projects p
                       JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
                       WHERE p.id=%s AND b.workspace_id=%s AND p.active
                         AND p.versioned_billing_target_id=%s AND p.versioned_delivery_target_id=%s
                         AND p.config_expires_at>clock_timestamp()
                         AND hookstride_data.versioned_delivery_configuration_fresh(p.id,false)
                         AND (""" + condition + ")",
                    (project_id, workspace_id, expected_target_id, expected_target_id),
                )
                generation = cursor.fetchone()
            if generation is None:
                continue
            try:
                with publisher.transaction(), publisher.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout='2s'")
                    cursor.execute("SET LOCAL statement_timeout='3s'")
                    query = (
                        "SELECT hookstride_data.publish_versioned_mtls_inbound(%s,%s,%s,%s)"
                        if inbound
                        else "SELECT hookstride_data.publish_versioned_mtls_delivery(%s,%s,%s,%s)"
                    )
                    cursor.execute(query, (expected_target_id, pin[0], project_id, generation[0]))
                    published += cursor.fetchone()[0]
            except Error as exc:
                if exc.sqlstate not in {"HSB02", "55P03", "57014"}:
                    raise
        last = batch[-1]
