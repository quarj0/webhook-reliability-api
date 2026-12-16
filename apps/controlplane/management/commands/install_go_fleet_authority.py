"""Install the initial Go fleet authority on an empty, pinned development target."""

import os
from pathlib import Path
from uuid import UUID

import psycopg
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from psycopg import sql

from apps.billing.go_escrow import GoEscrowConflict
from apps.controlplane.go_fleet_commission import _require_guards
from apps.webhooks.models import Project

SQL_ROOT = Path(__file__).resolve().parents[4] / "dataplane"
MIGRATIONS = (
    "paid_pending_publisher_draft.sql",
    "delivery_claim_authority_draft.sql",
    "delivery_retention_authority.sql",
)
# Match the least-privilege delivery integration fixture. The schema owner
# remains the control publisher; the worker never receives owner privileges.
WORKER_GRANTS = (
    "USAGE ON SCHEMA hookstride_data",
    "EXECUTE ON FUNCTION hookstride_data.prune_commissioned_history(uuid)",
    "SELECT ON hookstride_data.projects, hookstride_data.destinations, "
    "hookstride_data.destination_delivery, hookstride_data.delivery_outbox, hookstride_data.events",
    "UPDATE (lease_token, available_at, payload_contract_snapshot) "
    "ON hookstride_data.delivery_outbox",
    "DELETE, UPDATE (completed_attempts) ON hookstride_data.delivery_outbox",
    "SELECT, INSERT, UPDATE ON hookstride_data.destination_circuits",
    "SELECT, INSERT, UPDATE ON hookstride_data.destination_dispatch_limits",
    "SELECT, INSERT, DELETE ON hookstride_data.destination_permits",
    "INSERT(project_id,last_sequence), UPDATE(last_sequence), "
    "SELECT(last_sequence,project_id) ON hookstride_data.recovery_notice_sequences",
    "INSERT(project_id,sequence,destination_id,generation,kind,event_id) "
    "ON hookstride_data.recovery_notices",
    "INSERT ON hookstride_data.delivery_attempts",
    "UPDATE (status) ON hookstride_data.events",
)


def _verify_archived_inventory(cursor):
    """Permit inert, source-confirmed archived shells without removing any row."""
    cursor.execute("SELECT id, active FROM hookstride_data.projects ORDER BY id FOR UPDATE")
    rows = cursor.fetchall()
    if not rows:
        return
    if any(active for _, active in rows):
        raise CommandError("Active Go pilot projects require reviewed reconciliation.")
    ids = [pk for pk, _ in rows]
    with transaction.atomic(durable=True):
        archived = set(Project.objects.select_for_update(no_key=True).filter(
            pk__in=ids, is_active=False, django_admission_epoch__isnull=True,
        ).values_list("pk", flat=True))
        if archived != set(ids):
            raise CommandError("Unmatched or previously fenced Go projects require reconciliation.")
        # Source-confirmed archive only. Preserve metadata, but never silently
        # adopt historical usage, receipt, inbound authority or grant records.
        cursor.execute(
            """SELECT EXISTS (SELECT FROM hookstride_data.monthly_usage)
                 OR EXISTS (SELECT FROM hookstride_data.acceptance_receipts)
                 OR EXISTS (SELECT FROM hookstride_data.inbound_receipts)
                 OR EXISTS (SELECT FROM hookstride_data.managed_inbound_authority)
                 OR EXISTS (SELECT FROM hookstride_data.workspace_intake_projects)
                 OR EXISTS (SELECT FROM hookstride_data.inbound_source_configs)
                 OR EXISTS (SELECT FROM hookstride_data.dashboard_read_keys)
                 OR EXISTS (SELECT FROM hookstride_data.api_keys
                             WHERE revoked_at IS NULL
                               AND (expires_at IS NULL OR expires_at > statement_timestamp()))"""
        )
        if cursor.fetchone()[0]:
            raise CommandError("Archived Go projects retain credentials or metering history.")


def install(target, expected, roles, password):
    worker, legacy, publisher = roles
    if len(set(roles)) != 3 or any(not role or len(role.encode()) > 63 for role in roles):
        raise CommandError("Three distinct database login names are required.")
    if len(password) < 32:
        raise CommandError("Provide a separate worker password of at least 32 characters.")
    with target.transaction(), target.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '5s'")
        cursor.execute("SET LOCAL statement_timeout = '30s'")
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended('hookstride-fleet-bootstrap', 0))"
        )
        cursor.execute(
            """SELECT current_database(), id,
                      current_user = session_user AND current_user = (
                        SELECT pg_get_userbyid(relowner) FROM pg_class
                        WHERE oid='hookstride_data.projects'::regclass
                      )
               FROM hookstride_data.workspace_escrow_authority WHERE singleton"""
        )
        binding = cursor.fetchone()
        if not binding or binding[0] not in (
            "hookstride_go_staging", "hookstride_data_plane_test",
        ) or binding[1] != expected or not binding[2]:
            raise CommandError("Fleet installation requires the pinned development schema owner.")
        cursor.execute(
            "SELECT to_regclass('hookstride_data.fleet_bootstrap_v1') IS NOT NULL"
        )
        if cursor.fetchone()[0]:
            cursor.execute(
                """SELECT target_id, worker_login, legacy_login, publisher_login
                   FROM hookstride_data.fleet_bootstrap_v1 WHERE singleton"""
            )
            if cursor.fetchone() != (expected, *roles):
                raise CommandError("Existing fleet installation has a different binding.")
        else:
            # Never adopt a serving or partially migrated store. Inert archived
            # metadata can remain only after validating the source and target.
            cursor.execute("LOCK TABLE hookstride_data.projects IN ACCESS EXCLUSIVE MODE")
            cursor.execute(
                """SELECT EXISTS (SELECT FROM hookstride_data.delivery_outbox)
                   OR EXISTS (SELECT FROM hookstride_data.events)
                   OR EXISTS (SELECT FROM hookstride_data.workspace_intake_grants)
                   OR to_regclass('hookstride_data.compatible_delivery_logins') IS NOT NULL
                   OR EXISTS (SELECT FROM pg_roles WHERE rolname = ANY(%s))""",
                (list(roles),),
            )
            if cursor.fetchone()[0]:
                raise CommandError("Existing Go state or roles require reviewed reconciliation.")
            _verify_archived_inventory(cursor)
            for filename in MIGRATIONS:
                cursor.execute((SQL_ROOT / filename).read_text(encoding="utf-8"), prepare=False)
            for role in roles:
                # Legacy and publisher roles are reserved, passwordless identities;
                # never distribute credentials for them to a worker container.
                secret = sql.Literal(password) if role == worker else sql.SQL("NULL")
                cursor.execute(
                    sql.SQL(
                        "CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                        "NOREPLICATION NOBYPASSRLS NOINHERIT PASSWORD {}"
                    ).format(sql.Identifier(role), secret)
                )
            for grant in WORKER_GRANTS:
                cursor.execute(
                    sql.SQL("GRANT " + grant + " TO {}").format(sql.Identifier(worker))
                )
            cursor.execute(
                """INSERT INTO hookstride_data.compatible_delivery_logins
                   SELECT oid FROM pg_roles WHERE rolname=%s""",
                (worker,),
            )
            cursor.execute(
                """CREATE TABLE hookstride_data.fleet_bootstrap_v1 (
                       singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
                       target_id uuid NOT NULL,
                       worker_login text NOT NULL,
                       legacy_login text NOT NULL,
                       publisher_login text NOT NULL
                   )"""
            )
            cursor.execute(
                "REVOKE ALL ON hookstride_data.fleet_bootstrap_v1 FROM PUBLIC"
            )
            cursor.execute(
                """INSERT INTO hookstride_data.fleet_bootstrap_v1
                   (target_id, worker_login, legacy_login, publisher_login)
                   VALUES (%s,%s,%s,%s)""",
                (expected, *roles),
            )
        # Validate even if there are no customer workspaces. No per-project
        # authority is granted here and normal commissioning still checks fences.
        cursor.execute(
            """SELECT count(*) = 3 FROM pg_roles r
               WHERE rolname=ANY(%s) AND rolcanlogin AND NOT
                   (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls)
                 AND NOT EXISTS (SELECT FROM pg_auth_members m WHERE m.member=r.oid)
                 AND NOT has_any_column_privilege(r.oid,'hookstride_data.projects','INSERT,UPDATE')
                 AND NOT has_table_privilege(r.oid,'hookstride_data.projects','DELETE,TRUNCATE')""",
            (list(roles),),
        )
        if not cursor.fetchone()[0]:
            raise CommandError("Fleet login permissions do not satisfy the authority contract.")
        _require_guards(cursor, worker)


class Command(BaseCommand):
    help = "Install fleet guards on a pinned empty or verified inert development target."

    def add_arguments(self, parser):
        parser.add_argument("--expected-target-id", type=UUID, required=True)
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        if not options["apply"]:
            raise CommandError("Explicit --apply is required for installation.")
        dsn = os.getenv("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL")
        if not dsn:
            raise CommandError("Go sync database is not configured.")
        roles = tuple(os.getenv("HOOKSTRIDE_GO_FLEET_" + suffix, "") for suffix in (
            "WORKER_LOGIN", "LEGACY_LOGIN", "PUBLISHER_LOGIN",
        ))
        kwargs = {}
        if password := os.getenv("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_PASSWORD"):
            kwargs["password"] = password
        try:
            with psycopg.connect(dsn, autocommit=True, connect_timeout=5, **kwargs) as target:
                worker_password = os.getenv("HOOKSTRIDE_GO_WORKER_DATABASE_PASSWORD", "")
                install(target, options["expected_target_id"], roles, worker_password)
            # The role is bound to the actual secret given to the worker.
            # Never change passwords during routine reconciliation.
            with psycopg.connect(
                dsn, user=roles[0], password=worker_password, connect_timeout=5,
            ) as worker_connection:
                identity = worker_connection.execute("SELECT session_user").fetchone()
                if identity != (roles[0],):
                    raise CommandError("Fleet worker credentials do not match the bound login.")
        except (psycopg.Error, GoEscrowConflict, OSError):
            raise CommandError(
                "Fleet bootstrap failed; check the pinned target and guard schema."
            ) from None
        self.stdout.write("Fleet authority installation verified; no project activated.")
