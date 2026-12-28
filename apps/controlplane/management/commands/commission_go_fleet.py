"""Reconcile Go ownership from the workspace registry, not a fixed project list."""

import os
from uuid import UUID

import psycopg
from django.core.exceptions import ObjectDoesNotExist
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection
from rest_framework.exceptions import PermissionDenied

from apps.billing.go_escrow import GoEscrowConflict, _target_identity
from apps.controlplane.go_delivery_sync import delivery_config_key
from apps.controlplane.go_fleet_commission import _require_guards, commission_workspace
from apps.controlplane.go_inbound_sync import inbound_config_key
from apps.controlplane.go_production_refresh import refresh_commissioned_workspace
from apps.controlplane.go_project_sync import ProjectSyncConflict
from apps.events.django_admission import AdmissionFreezeConflict
from apps.webhooks.models import Account, Project

WORKSPACE_BATCH_SIZE = 100


def active_workspace_ids():
    """Enumerate bounded pages; no named cursor across workspace transactions."""
    eligible = Account.objects.filter(
        is_active=True, projects__is_active=True,
        projects__environment=Project.Environment.PRODUCTION,
    ).order_by("pk").values_list("pk", flat=True).distinct()
    after = None
    while True:
        page = eligible if after is None else eligible.filter(pk__gt=after)
        workspaces = list(page[:WORKSPACE_BATCH_SIZE])
        if not workspaces:
            return
        yield from workspaces
        after = workspaces[-1]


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
        or source.info.host != target.info.host or source.info.port != target.info.port
    ):
        raise GoEscrowConflict("Production control database binding does not match.")
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT id FROM hookstride_data.workspace_escrow_authority
               WHERE singleton AND current_user = session_user
                 AND session_user = (SELECT pg_get_userbyid(relowner) FROM pg_class
                     WHERE oid = 'public.webhooks_project'::regclass)
                 AND current_setting('session_replication_role') = 'origin'""",
        )
        row = cursor.fetchone()
        if row != (expected_target_id,) or cursor.fetchone() is not None:
            raise GoEscrowConflict("Production control database target identity does not match.")


class Command(BaseCommand):
    help = "Commission and refresh eligible Go workspaces using the prepared authority contract."

    def add_arguments(self, parser):
        parser.add_argument("--staging", action="store_true")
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
            help="Refresh owned workspaces and commission pristine initial Free workspaces.",
        )
        parser.add_argument("--expected-target-id", required=True, type=UUID)

    def handle(self, *args, **options):
        if options.get("staging"):
            if (
                options.get("production_refresh") or options.get("refresh_only")
                or os.environ.get("HOOKSTRIDE_WORKER_ISOLATION") == "production"
            ):
                raise CommandError("Staging cannot be combined with production or refresh modes.")
            from apps.controlplane.staging_commission import Command as StagingCommand
            return StagingCommand(stdout=self.stdout, stderr=self.stderr).handle(*args, **options)

        production_refresh = options.get("production_refresh", False)
        # Production has a dedicated least-privilege connection. Never fall
        # back to the operator/pilot DSN when the publisher secret is absent.
        dsn_key = (
            "HOOKSTRIDE_GO_PUBLISHER_DATABASE_URL" if production_refresh
            else "HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL"
        )
        dsn = os.environ.get(dsn_key, "").strip()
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
        password_key = (
            "HOOKSTRIDE_GO_PUBLISHER_DATABASE_PASSWORD" if production_refresh
            else "HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_PASSWORD"
        )
        password = os.environ.get(password_key)
        kwargs = {"password": password} if password else {}
        if production_refresh and os.environ.get("HOOKSTRIDE_WORKER_ISOLATION") == "production":
            # The isolated Celery worker has no public database route. Reuse
            # the verified TCP gateway while retaining the DSN's TLS hostname.
            if (
                os.environ.get("POSTGRES_CONNECT_HOSTADDR") != "10.240.242.4"
                or os.environ.get("POSTGRES_CONNECT_PORT") != "5432"
            ):
                raise CommandError("Production publisher requires the isolated database gateway.")
            kwargs.update(hostaddr="10.240.242.4", port=5432)
        refresh_only = production_refresh or options.get("refresh_only", False)
        counts = {"activated": 0, "draining": 0, "refreshed": 0, "blocked": 0}
        if refresh_only:
            counts["uncommissioned"] = 0
        try:
            target_connection = psycopg.connect(dsn, autocommit=True, connect_timeout=5, **kwargs)
        except psycopg.Error as exc:
            raise CommandError(
                f"Fleet database connection failed (SQLSTATE {exc.sqlstate or 'unknown'})."
            ) from None
        with target_connection as target:
            try:
                if _target_identity(target) != options["expected_target_id"]:
                    raise GoEscrowConflict("Go target identity does not match.")
                if production_refresh:
                    _require_production_refresh(target, options["expected_target_id"], roles)
                with target.transaction(), target.cursor() as cursor:
                    cursor.execute("SET TRANSACTION READ ONLY")
                    cursor.execute("SET LOCAL statement_timeout = '5s'")
                    if production_refresh:
                        cursor.execute(
                            """SELECT hookstride_data.verify_production_publisher(%s)""",
                            (options["expected_target_id"],),
                        )
                        if cursor.fetchone() != (True,):
                            raise GoEscrowConflict("Restricted production publisher proof failed.")
                    else:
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
            for workspace in active_workspace_ids():
                try:
                    scope = {
                        "workspace_id": workspace,
                        "expected_target_id": options["expected_target_id"],
                        "delivery_key": delivery,
                        "inbound_key": inbound,
                    }
                    if production_refresh:
                        state = refresh_commissioned_workspace(target, **scope)
                    else:
                        state = commission_workspace(
                            target, **scope, **roles,
                            **({"refresh_only": True} if refresh_only else {}),
                        )
                    counts[state] += 1
                except (GoEscrowConflict, AdmissionFreezeConflict, ProjectSyncConflict) as exc:
                    counts["blocked"] += 1
                    self.stderr.write(f"Workspace {workspace} blocked: {exc}")
                except (DatabaseError, psycopg.Error, ObjectDoesNotExist, PermissionDenied):
                    counts["blocked"] += 1
                    self.stderr.write(f"Workspace {workspace} blocked by database guard.")
        self.stdout.write(str(counts))
        if counts["blocked"]:
            raise CommandError("Some workspaces could not safely transfer ownership.")

