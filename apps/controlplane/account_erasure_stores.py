"""External erasure ledger and Go project cleanup."""

import hashlib
import hmac

import psycopg
from django.conf import settings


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


def initialize_journal():
    with journal_connection() as connection:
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
        cursor.execute("""
            SELECT user_id, identity_digest, workspace_ids, project_ids
            FROM hookstride_account_erasures ORDER BY confirmed_at
        """)
        yield from cursor


def go_project_erasure(projects, *, purge):
    if not projects:
        return
    with psycopg.connect(settings.ACCOUNT_ERASURE_GO_DATABASE_URL, connect_timeout=5) as connection:
        connection.execute("SET LOCAL lock_timeout = '5s'")
        connection.execute("SET LOCAL statement_timeout = '30s'")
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
