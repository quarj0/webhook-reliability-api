"""External erasure ledger and Go project cleanup."""

import hashlib
import hmac
from uuid import UUID

import psycopg
from django.conf import settings
from django.core.management.base import CommandError

from apps.billing.models import WorkspaceGoAllocation


def identity_digest(email):
    return hmac.new(
        settings.ACCOUNT_ERASURE_JOURNAL_KEY.encode(),
        email.strip().lower().encode(),
        hashlib.sha256,
    ).hexdigest()


def journal_connection():
    return psycopg.connect(
        settings.ACCOUNT_ERASURE_JOURNAL_DSN,
        connect_timeout=5,
        options="-c statement_timeout=5000 -c lock_timeout=3000",
    )


def verify_journal_identity(connection):
    """Never write or replay a journal other than the independently pinned one."""
    rows = connection.execute("SELECT id FROM hookstride_erasure_journal_identity").fetchall()
    if rows != [(UUID(settings.ACCOUNT_ERASURE_JOURNAL_ID),)]:
        raise psycopg.OperationalError("Account erasure journal identity mismatch.")


def initialize_journal():
    with journal_connection() as connection:
        verify_journal_identity(connection)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS hookstride_account_erasures (
                user_id bigint NOT NULL,
                identity_digest text NOT NULL,
                workspace_ids uuid[] NOT NULL,
                project_ids uuid[] NOT NULL,
                confirmed_at timestamptz NOT NULL,
                PRIMARY KEY (user_id, identity_digest)
            )
        """)


def journal_scope(job):
    with journal_connection() as connection:
        verify_journal_identity(connection)
        connection.execute(
            """
            INSERT INTO hookstride_account_erasures AS recorded
            (user_id, identity_digest, workspace_ids, project_ids, confirmed_at)
            VALUES (%s, %s, %s::uuid[], %s::uuid[], %s)
            ON CONFLICT (user_id, identity_digest) DO UPDATE SET
                workspace_ids = ARRAY(
                    SELECT DISTINCT unnest(recorded.workspace_ids || EXCLUDED.workspace_ids)
                ),
                project_ids = ARRAY(
                    SELECT DISTINCT unnest(recorded.project_ids || EXCLUDED.project_ids)
                )
        """,
            (
                job.user_id,
                identity_digest(job.user.email),
                job.workspace_ids,
                job.project_ids,
                job.confirmed_at,
            ),
        )


def journal_entries():
    with (
        journal_connection() as connection,
        connection.cursor(name="account_erasure_restore") as cursor,
    ):
        verify_journal_identity(connection)
        cursor.execute("""
            SELECT user_id, identity_digest, workspace_ids, project_ids
            FROM hookstride_account_erasures ORDER BY confirmed_at
        """)
        yield from cursor


def _purge_workspace_escrow(connection, workspaces, projects):
    if not connection.execute(
        "SELECT to_regclass('hookstride_data.workspace_intake_projects') IS NOT NULL"
    ).fetchone()[0]:
        return  # Offline restore of a snapshot from before the Go escrow schema.
    scope_conflict, open_grant = connection.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM hookstride_data.workspace_intake_projects
            WHERE (workspace_id = ANY(%s::uuid[])) <> (project_id = ANY(%s::uuid[]))
        ) OR EXISTS (
            SELECT 1 FROM hookstride_data.workspace_intake_grant_projects gp
            JOIN hookstride_data.workspace_intake_grants g USING (allocation_id)
            WHERE (g.workspace_id = ANY(%s::uuid[])) <> (gp.project_id = ANY(%s::uuid[]))
        ), EXISTS (
            SELECT 1 FROM hookstride_data.workspace_intake_grants
            WHERE workspace_id = ANY(%s::uuid[]) AND sealed_at IS NULL
        )
        """,
        (workspaces, projects, workspaces, projects, workspaces),
    ).fetchone()
    if scope_conflict or open_grant:
        raise CommandError("Go escrow scope or settlement needs review before erasure.")
    connection.execute(
        """
        DELETE FROM hookstride_data.workspace_intake_grant_projects gp
        USING hookstride_data.workspace_intake_grants g
        WHERE gp.allocation_id = g.allocation_id AND g.workspace_id = ANY(%s::uuid[])
        """,
        (workspaces,),
    )
    for table in ("workspace_intake_projects", "workspace_intake_grants"):
        connection.execute(
            psycopg.sql.SQL(
                "DELETE FROM hookstride_data.{} WHERE workspace_id = ANY(%s::uuid[])"
            ).format(psycopg.sql.Identifier(table)),
            (workspaces,),
        )


def _validate_escrow_authority(connection, workspaces):
    expected = set(WorkspaceGoAllocation.objects.filter(
        workspace_id__in=workspaces, target_id__isnull=False,
    ).values_list("target_id", flat=True).distinct())
    if not expected:
        return
    row = connection.execute(
        "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
    ).fetchone()
    if row is None or expected != {row[0]}:
        raise CommandError("Go erasure must use the workspace's authoritative escrow database.")


def go_project_erasure(projects, *, workspaces, purge):
    if not projects and not workspaces:
        return
    with psycopg.connect(settings.ACCOUNT_ERASURE_GO_DATABASE_URL, connect_timeout=5) as connection:
        connection.execute("SET LOCAL lock_timeout = '5s'")
        connection.execute("SET LOCAL statement_timeout = '30s'")
        _validate_escrow_authority(connection, workspaces)
        # Escrow operations take the same workspace lock before Go project/grant rows.
        for workspace in sorted(map(str, workspaces)):
            connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"hookstride-go-escrow:{workspace}",),
            )
        for project in sorted(map(str, projects)):
            connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"hookstride-go-project-sync:{project}",),
            )
        connection.execute(
            "UPDATE hookstride_data.projects SET active = false WHERE id = ANY(%s::uuid[])",
            (projects,),
        )
        if not purge:
            return
        _purge_workspace_escrow(connection, workspaces, projects)
        if connection.execute(
            "SELECT to_regclass('hookstride_data.credit_holds') IS NOT NULL"
        ).fetchone()[0]:
            connection.execute(
                """DELETE FROM hookstride_data.credit_hold_expiry_notices
                   WHERE workspace_id = ANY(%s::uuid[])""", (workspaces,),
            )
            connection.execute(
                """DELETE FROM hookstride_data.credit_holds
                   WHERE project_id = ANY(%s::uuid[]) AND workspace_id = ANY(%s::uuid[])""",
                (projects, workspaces),
            )
        connection.execute(
            "DELETE FROM hookstride_data.delivery_outbox WHERE scope_project = ANY(%s::uuid[])",
            (projects,),
        )
        connection.execute(
            """
            DELETE FROM hookstride_data.delivery_attempts a USING hookstride_data.events e
            WHERE a.event_id = e.id AND e.project_id = ANY(%s::uuid[])
        """,
            (projects,),
        )
        connection.execute(
            "DELETE FROM hookstride_data.events WHERE project_id = ANY(%s::uuid[])",
            (projects,),
        )
        # All identifiers below are static schema names.
        for table in (
            "destination_delivery",
            "dashboard_read_keys",
            "api_keys",
            "monthly_usage",
            "acceptance_receipts",
            "inbound_receipts",
            "destinations",
        ):
            connection.execute(
                psycopg.sql.SQL(
                    "DELETE FROM hookstride_data.{} WHERE project_id = ANY(%s::uuid[])"
                ).format(psycopg.sql.Identifier(table)),
                (projects,),
            )
        connection.execute(
            "DELETE FROM hookstride_data.projects WHERE id = ANY(%s::uuid[])",
            (projects,),
        )
