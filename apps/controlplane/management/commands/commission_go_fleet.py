"""Reconcile Go ownership from the workspace registry, not a fixed project list."""

import os
from contextlib import ExitStack
from datetime import UTC
from uuid import UUID

import psycopg
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection
from django.utils import timezone
from psycopg.conninfo import conninfo_to_dict

from apps.billing.go_escrow import GoEscrowConflict, _target_identity, reconcile_open_usage
from apps.billing.models import WorkspaceGoAllocation
from apps.controlplane.go_delivery_sync import delivery_config_key
from apps.controlplane.go_fleet_commission import _require_guards, commission_workspace
from apps.controlplane.go_inbound_sync import inbound_config_key
from apps.controlplane.go_project_sync import ProjectSyncConflict
from apps.controlplane.go_replay_publisher_preflight import (
    ReplayPublisherIdentityError,
    replay_publisher_ready,
)
from apps.controlplane.go_staging_replay_refresh import publish_workspace_replay
from apps.controlplane.go_versioned_project_commission import has_versioned_workspace_history
from apps.controlplane.go_versioned_scope_refresh import (
    refresh_versioned_workspace,
    scope_publishers,
)
from apps.destinations.models import StudioVerifier
from apps.events.django_admission import AdmissionFreezeConflict
from apps.webhooks.models import Account, Project

WORKSPACE_BATCH_SIZE = 100


def sync_studio_verifier(target, expected_target):
    # A missing migration during rolling deployment must not block ordinary delivery.
    with target.transaction(), target.cursor() as cursor:
        cursor.execute("SET LOCAL statement_timeout = '3s'")
        cursor.execute("SELECT to_regclass('hookstride_data.studio_verifier')")
        if cursor.fetchone()[0] is None:
            return
        public = StudioVerifier.objects.filter(pk=1).values_list("public_key", flat=True).first()
        if not public or len(public) != 32:
            cursor.execute("DELETE FROM hookstride_data.studio_verifier WHERE singleton")
            return
        cursor.execute(
            """INSERT INTO hookstride_data.studio_verifier(singleton, public_key, expires_at)
               SELECT true, %s, statement_timestamp() + interval '5 minutes'
               FROM hookstride_data.workspace_escrow_authority WHERE singleton AND id=%s
               ON CONFLICT (singleton) DO UPDATE SET
                   public_key=EXCLUDED.public_key, expires_at=EXCLUDED.expires_at""",
            (bytes(public), expected_target),
        )


def sync_versioned_control_verifier(target, expected_target, manifest):
    with target.transaction(),target.cursor() as cursor:
        cursor.execute("SET LOCAL statement_timeout = '3s'")
        cursor.execute(
            "SELECT to_regprocedure("
            "'hookstride_data.publish_versioned_private_control_verifier(uuid,text)')",
        )
        if cursor.fetchone()[0] is None:
            return False
        cursor.execute(
            "SELECT hookstride_data.publish_versioned_private_control_verifier(%s,%s)",
            (expected_target,manifest),
        )
        return cursor.fetchone()==(True,)


def refresh_usage(target, workspace, target_id):
    # Observe cumulative admissions without settling or debiting the grant again.
    month = timezone.now().astimezone(UTC).date().replace(day=1)
    allocation_id = WorkspaceGoAllocation.objects.filter(
        workspace_id=workspace, target_id=target_id, month=month, consumed__isnull=True,
    ).values_list("pk", flat=True).first()
    if allocation_id is not None:
        reconcile_open_usage(target, workspace_id=workspace, allocation_id=allocation_id)


def active_workspace_ids():
    """Enumerate bounded pages; no named cursor across workspace transactions."""
    eligible = (
        Account.objects.filter(
            is_active=True,
            projects__is_active=True,
            projects__environment=Project.Environment.PRODUCTION,
        )
        .order_by("pk")
        .values_list("pk", flat=True)
        .distinct()
    )
    after = None
    while True:
        page = eligible if after is None else eligible.filter(pk__gt=after)
        workspaces = list(page[:WORKSPACE_BATCH_SIZE])
        if not workspaces:
            return
        yield from workspaces
        after = workspaces[-1]


class Command(BaseCommand):
    help = "Commission and refresh eligible Go workspaces using the prepared authority contract."

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--apply", action="store_true")
        mode.add_argument(
            "--check",
            action="store_true",
            help="Check fleet prerequisites without writes.",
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
        counts = {"activated": 0, "draining": 0, "refreshed": 0, "blocked": 0}
        publisher = None
        polling_publisher = None
        from apps.controlplane.polling_secrets import polling_secret

        polling_publisher_dsn = (
            os.environ.get("HOOKSTRIDE_GO_STAGING_POLLING_PUBLISHER_DSN")
            or polling_secret("publisher.url")
        )
        with ExitStack() as connections:
            target = connections.enter_context(
                psycopg.connect(dsn, autocommit=True, connect_timeout=5, **kwargs)
            )
            if polling_publisher_dsn:
                try:
                    params = conninfo_to_dict(polling_publisher_dsn)
                    if (
                        target.info.dbname != "hookstride_go_staging"
                        or params.get("dbname") != "hookstride_go_staging"
                        or params.get("user") != "hookstride_go_fleet_publisher"
                        or roles["publisher_login"] != params["user"]
                        or not params.get("password")
                        or not params.get("host")
                        or "," in params["host"]
                        or set(params)
                        - {
                            "host",
                            "port",
                            "dbname",
                            "user",
                            "password",
                            "sslmode",
                            "sslrootcert",
                        }
                        or (
                            params.get("sslmode") != "verify-full"
                            and not (
                                params["host"] in {"127.0.0.1", "::1"}
                                and params.get("sslmode") == "disable"
                            )
                        )
                    ):
                        raise CommandError("Polling requires a pinned, separate staging publisher.")
                    polling_publisher = connections.enter_context(
                        psycopg.connect(
                            polling_publisher_dsn,
                            autocommit=True,
                            connect_timeout=5,
                        )
                    )
                    receipt = polling_publisher.execute(
                        "SELECT hookstride_data.polling_publisher_ready(%s)",
                        (options["expected_target_id"],),
                    ).fetchone()
                    if (
                        polling_publisher.info.user != "hookstride_go_fleet_publisher"
                        or polling_publisher.info.dbname != "hookstride_go_staging"
                        or receipt != (True,)
                    ):
                        raise CommandError("The polling publisher identity does not match staging.")
                except ValueError, TypeError, psycopg.Error:
                    raise CommandError("Polling publisher preflight failed.") from None
            publisher_dsn = os.environ.get("HOOKSTRIDE_GO_STAGING_REPLAY_PUBLISHER_DSN")
            if publisher_dsn or polling_publisher is not None:
                if target.info.dbname != "hookstride_go_staging":
                    raise CommandError("Replay requires a pinned staging publisher.")
                try:
                    publisher = (
                        polling_publisher
                        if not publisher_dsn
                        else connections.enter_context(
                            psycopg.connect(publisher_dsn, autocommit=True, connect_timeout=5)
                        )
                    )
                    if not replay_publisher_ready(publisher, options["expected_target_id"]):
                        if publisher_dsn:
                            raise CommandError(
                                "Restricted replay publisher authority is missing or incomplete; "
                                "verify the reviewed staging replay installation."
                            )
                        publisher = None
                        self.stderr.write(
                            "Restricted polling publisher lacks complete replay capability; "
                            "ordinary delivery remains available."
                        )
                except ReplayPublisherIdentityError as exc:
                    raise CommandError(str(exc)) from None
                except psycopg.Error:
                    if publisher_dsn:
                        raise CommandError("Replay publisher preflight failed.") from None
                    publisher = None
                    self.stderr.write(
                        "Restricted polling publisher replay preflight unavailable; "
                        "ordinary delivery remains available."
                    )
            try:
                if _target_identity(target) != options["expected_target_id"]:
                    raise GoEscrowConflict("Go target identity does not match.")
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
            except psycopg.Error as exc:
                raise CommandError(
                    f"Fleet database preflight failed (SQLSTATE {exc.sqlstate or 'unknown'})."
                ) from None
            # Installed normal versioned authority selects the same-DB
            # publishers automatically. No per-workspace or plan feature flag.
            try:
                with target.cursor() as cursor:
                    cursor.execute(
                        """SELECT CASE WHEN to_regclass(
                          'hookstride_data.versioned_billing_connection_pin') IS NULL
                          THEN 'legacy' ELSE 'versioned' END""",
                    )
                    capability = cursor.fetchone()
            except psycopg.Error:
                raise CommandError("Versioned fleet capability unavailable.") from None
            if capability not in {("legacy",), ("versioned",)}:
                raise CommandError("Versioned fleet capability unavailable.")
            versioned_scope = None
            if capability == ("versioned",):
                try:
                    versioned_scope = connections.enter_context(
                        scope_publishers(options["expected_target_id"]),
                    )
                except (GoEscrowConflict, DatabaseError, psycopg.Error):
                    raise CommandError("Versioned fleet publisher identity unavailable.") from None
            if options["check"]:
                self.stdout.write("Fleet target identity, roles and database guards verified.")
                return
            try:
                sync_studio_verifier(target, options["expected_target_id"])
            except (DatabaseError, psycopg.Error):
                self.stderr.write("Studio verifier sync unavailable. Existing trust will expire.")
            if versioned_scope is not None:
                try:
                    sync_versioned_control_verifier(
                        target,options["expected_target_id"],versioned_scope[0],
                    )
                except (DatabaseError,psycopg.Error):
                    self.stderr.write("Private control verifier unavailable. Trust will expire.")
                from apps.billing.paid_activation_configuration import (
                    atomic_paid_configuration_installed,
                )
                from apps.billing.versioned_lifecycle import activate_verified_pending
                from apps.controlplane.go_versioned_project_commission import (
                    _prepare_versioned_workspace_configuration_locked,
                )

                with connection.cursor() as cursor:
                    atomic_configured = atomic_paid_configuration_installed(cursor)
                if atomic_configured:
                    manifest,_,_=versioned_scope

                    def prepare_paid(workspace_id,target_id,expected_manifest):
                        if target_id!=options["expected_target_id"] or expected_manifest!=manifest:
                            raise GoEscrowConflict("Paid activation target or manifest changed.")
                        _prepare_versioned_workspace_configuration_locked(
                            target,workspace_id=workspace_id,expected_target_id=target_id,
                            delivery_key=delivery,inbound_key=inbound,**roles,
                        )

                    activated,blocked=activate_verified_pending(
                        options["expected_target_id"],manifest,prepare_delivery=prepare_paid,
                    )
                    self.stdout.write(
                        f"Verified paid activation: {activated} completed, {blocked} pending."
                    )
            for workspace in active_workspace_ids():
                try:
                    refresh_usage(target, workspace, options["expected_target_id"])
                except (GoEscrowConflict, DatabaseError, psycopg.Error,
                        WorkspaceGoAllocation.DoesNotExist):
                    self.stderr.write(f"Workspace {workspace} usage refresh failed.")
                try:
                    state = commission_workspace(
                        target,
                        workspace_id=workspace,
                        expected_target_id=options["expected_target_id"],
                        delivery_key=delivery,
                        inbound_key=inbound,
                        polling_publisher=polling_publisher,
                        **roles,
                    )
                    if versioned_scope is not None and has_versioned_workspace_history(
                        target, workspace,
                    ):
                        # commission_workspace's owner transaction is already
                        # committed; restricted publication must not hold its locks.
                        ready = refresh_versioned_workspace(
                            target, workspace, options["expected_target_id"], delivery,
                            versioned_scope,
                        )
                        state = ("refreshed" if ready and state == "draining"
                                 else state if ready else "draining")
                    elif publisher is not None and state in {"activated", "refreshed"}:
                        publish_workspace_replay(target, publisher, workspace, delivery)
                    counts[state] += 1
                except (GoEscrowConflict, AdmissionFreezeConflict, ProjectSyncConflict) as exc:
                    counts["blocked"] += 1
                    self.stderr.write(f"Workspace {workspace} blocked: {exc}")
                except DatabaseError, psycopg.Error:
                    counts["blocked"] += 1
                    self.stderr.write(f"Workspace {workspace} blocked by database guard.")
        self.stdout.write(str(counts))
        if counts["blocked"]:
            raise CommandError("Some workspaces could not safely transfer ownership.")
