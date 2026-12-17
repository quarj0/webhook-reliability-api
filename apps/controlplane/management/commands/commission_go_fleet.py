"""Reconcile Go ownership from the workspace registry, not a fixed project list."""

import os
from uuid import UUID

import psycopg
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection

from apps.billing.go_escrow import GoEscrowConflict, _target_identity
from apps.controlplane.go_delivery_sync import delivery_config_key
from apps.controlplane.go_fleet_commission import _require_guards, commission_workspace
from apps.controlplane.go_inbound_sync import inbound_config_key
from apps.controlplane.go_project_sync import ProjectSyncConflict
from apps.events.django_admission import AdmissionFreezeConflict
from apps.webhooks.models import Account

PRODUCTION_ROLES = {
    "worker_login": "hookstride_prod_go_worker",
    "legacy_login": "hookstride_prod_go_legacy",
    "publisher_login": "hookstride_prod_go_publisher",
}


def _verified_tls(conn):
    return (
        conn.pgconn.ssl_in_use
        and conn.info.get_parameters().get("sslmode") == "verify-full"
        and bool(conn.info.host)
        and "," not in conn.info.host
    )


def _require_production_refresh(target, expected_target_id, roles):
    """The control and publisher sessions must reach the same pinned shared database."""
    if roles != PRODUCTION_ROLES or not _verified_tls(target):
        raise GoEscrowConflict("Production refresh requires pinned roles and verified TLS.")
    connection.ensure_connection()
    source = connection.connection
    if (
        connection.vendor != "postgresql" or source is None or not _verified_tls(source)
        or source.info.dbname != target.info.dbname
    ):
        raise GoEscrowConflict("Production control database binding does not match.")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton",
        )
        row = cursor.fetchone()
        if row != (expected_target_id,) or cursor.fetchone() is not None:
            raise GoEscrowConflict("Production control database target identity does not match.")


class Command(BaseCommand):
    help = "Commission and refresh eligible Go workspaces using the prepared authority contract."

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--apply", action="store_true")
        mode.add_argument(
            "--check", action="store_true", help="Check fleet prerequisites without writes.",
        )
        mode.add_argument(
            "--refresh-only", action="store_true",
            help="Refresh existing Go ownership without transferring new workspaces.",
        )
        mode.add_argument(
            "--production-refresh", action="store_true",
            help="Refresh already-owned production workspaces on the pinned shared TLS database.",
        )
        parser.add_argument("--expected-target-id", required=True, type=UUID)

    def handle(self, *args, **options):
        dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL", "")
        roles = {
            "worker_login": os.environ.get("HOOKSTRIDE_GO_FLEET_WORKER_LOGIN", ""),
            "legacy_login": os.environ.get("HOOKSTRIDE_GO_FLEET_LEGACY_LOGIN", ""),
            "publisher_login": os.environ.get("HOOKSTRIDE_GO_FLEET_PUBLISHER_LOGIN", ""),
        }
        if not dsn or not all(roles.values()) or len(set(roles.values())) != 3:
            raise CommandError("Configure the pinned target and distinct fleet database roles.")
        try:
            delivery = delivery_config_key(os.environ.get("HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY", ""))
            inbound = inbound_config_key(os.environ.get("HOOKSTRIDE_GO_INBOUND_CONFIG_KEY", ""))
        except ValueError as exc:
            raise CommandError(str(exc)) from None
        password = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_PASSWORD")
        kwargs = {"password": password} if password else {}
        production_refresh = options.get("production_refresh", False)
        refresh_only = production_refresh or options.get("refresh_only", False)
        counts = {"activated": 0, "draining": 0, "refreshed": 0, "blocked": 0}
        if refresh_only:
            counts["uncommissioned"] = 0
        with psycopg.connect(dsn, autocommit=True, connect_timeout=5, **kwargs) as target:
            try:
                if _target_identity(target) != options["expected_target_id"]:
                    raise GoEscrowConflict("Go target identity does not match.")
                if production_refresh:
                    _require_production_refresh(target, options["expected_target_id"], roles)
                with target.transaction(), target.cursor() as cursor:
                    cursor.execute("SET TRANSACTION READ ONLY")
                    cursor.execute("SET LOCAL statement_timeout = '5s'")
                    cursor.execute(
                        """SELECT count(*) = 3 FROM pg_roles
                           WHERE rolname::text = ANY(%s::text[]) AND rolcanlogin
                           AND NOT (rolsuper OR rolcreaterole OR rolcreatedb
                                    OR rolreplication OR rolbypassrls)
                           AND NOT EXISTS (
                               SELECT FROM pg_auth_members WHERE member = pg_roles.oid
                           )""",
                        (list(roles.values()),),
                    )
                    if not cursor.fetchone()[0]:
                        raise GoEscrowConflict(
                            "Configured fleet login names must match three existing, distinct "
                            "unprivileged PostgreSQL roles."
                        )
                    _require_guards(cursor, roles["worker_login"])
            except GoEscrowConflict as exc:
                raise CommandError(str(exc)) from None
            except DatabaseError:
                raise CommandError("Production control database preflight failed.") from None
            except psycopg.Error as exc:
                raise CommandError(
                    f"Fleet database preflight failed (SQLSTATE {exc.sqlstate or 'unknown'})."
                ) from None
            if options.get("check", False):
                self.stdout.write("Fleet target identity, roles and database guards verified.")
                return
            if production_refresh:
                # Session lock spans the entire sweep, including its independent
                # workspace transactions. Closing target releases it on exit/crash.
                with target.cursor() as cursor:
                    cursor.execute("SELECT pg_try_advisory_lock(1213417296, 2)")
                    if cursor.fetchone() != (True,):
                        self.stdout.write("Production refresh already running.")
                        return
            ids = Account.objects.filter(
                is_active=True, projects__is_active=True,
            ).order_by("pk").values_list("pk", flat=True).distinct()
            for workspace in ids.iterator(chunk_size=100):
                try:
                    state = commission_workspace(
                        target, workspace_id=workspace,
                        expected_target_id=options["expected_target_id"],
                        delivery_key=delivery, inbound_key=inbound, **roles,
                        **({"refresh_only": True} if refresh_only else {}),
                    )
                    counts[state] += 1
                except (GoEscrowConflict, AdmissionFreezeConflict, ProjectSyncConflict) as exc:
                    counts["blocked"] += 1
                    self.stderr.write(f"Workspace {workspace} blocked: {exc}")
                except (DatabaseError, psycopg.Error):
                    counts["blocked"] += 1
                    self.stderr.write(f"Workspace {workspace} blocked by database guard.")
        self.stdout.write(str(counts))
        if counts["blocked"]:
            raise CommandError("Some workspaces could not safely transfer ownership.")

