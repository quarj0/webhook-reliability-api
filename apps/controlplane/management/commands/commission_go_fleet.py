"""Reconcile Go ownership from the workspace registry, not a fixed project list."""

import os
from uuid import UUID

import psycopg
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from apps.billing.go_escrow import GoEscrowConflict
from apps.controlplane.go_delivery_sync import delivery_config_key
from apps.controlplane.go_fleet_commission import _require_guards, commission_workspace
from apps.controlplane.go_history_key import fleet_history_token
from apps.controlplane.go_inbound_sync import inbound_config_key
from apps.controlplane.go_project_sync import ProjectSyncConflict
from apps.events.django_admission import AdmissionFreezeConflict
from apps.webhooks.models import Account


class Command(BaseCommand):
    help = "Commission and refresh eligible Go workspaces using the prepared authority contract."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--expected-target-id", required=True, type=UUID)

    def handle(self, *args, **options):
        if not options["apply"]:
            raise CommandError("Explicit --apply is required to commission workspaces.")
        dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL", "")
        role_env = {
            "HOOKSTRIDE_GO_FLEET_WORKER_LOGIN": "worker_login",
            "HOOKSTRIDE_GO_FLEET_LEGACY_LOGIN": "legacy_login",
            "HOOKSTRIDE_GO_FLEET_PUBLISHER_LOGIN": "publisher_login",
        }
        role_values = {name: os.environ.get(name, "") for name in role_env}
        roles = {key: role_values[name] for name, key in role_env.items()}
        missing = [
            name for name, value in {
                "HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL": dsn,
                **role_values,
                "HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY": os.environ.get(
                    "HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY", ""
                ),
                "HOOKSTRIDE_GO_INBOUND_CONFIG_KEY": os.environ.get(
                    "HOOKSTRIDE_GO_INBOUND_CONFIG_KEY", ""
                ),
            }.items() if not value
        ]
        if missing:
            raise CommandError(
                "Configure required Go fleet dependencies: " + ", ".join(missing)
            )
        roles = {key: role_values[name] for name, key in role_env.items()}
        try:
            delivery = delivery_config_key(os.environ["HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY"])
            inbound = inbound_config_key(os.environ["HOOKSTRIDE_GO_INBOUND_CONFIG_KEY"])
            if (
                os.getenv("HOOKSTRIDE_RUNTIME_ROLE") == "hosted-publisher"
                or settings.GO_FLEET_HISTORY_KEY
            ):
                fleet_history_token(settings.GO_FLEET_HISTORY_KEY, UUID(int=0))
        except ValueError as exc:
            raise CommandError(str(exc)) from None
        password = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_PASSWORD")
        kwargs = {"password": password} if password else {}
        counts = {
            "activated": 0, "draining": 0, "refreshed": 0, "idle": 0,
            "billing_paused": 0, "blocked": 0,
        }
        with psycopg.connect(dsn, autocommit=True, connect_timeout=5, **kwargs) as target:
            try:
                with target.transaction(), target.cursor() as cursor:
                    cursor.execute(
                        "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
                    )
                    if cursor.fetchone() != (options["expected_target_id"],):
                        raise GoEscrowConflict("Go target identity does not match.")
                    _require_guards(cursor, roles["worker_login"])
            except (GoEscrowConflict, psycopg.Error):
                raise CommandError("Go fleet authority is not ready.") from None
            # Include active workspaces with only archived projects so their Go
            # authority is retired even after deletion of the final project.
            ids = Account.objects.filter(
                is_active=True, projects__isnull=False,
            ).order_by("pk").values_list("pk", flat=True).distinct()
            for workspace in ids.iterator(chunk_size=100):
                try:
                    state = commission_workspace(
                        target, workspace_id=workspace,
                        expected_target_id=options["expected_target_id"],
                        delivery_key=delivery, inbound_key=inbound, **roles,
                    )
                    counts[state] += 1
                except (GoEscrowConflict, AdmissionFreezeConflict, ProjectSyncConflict) as exc:
                    counts["blocked"] += 1
                    self.stderr.write(f"Workspace {workspace} blocked: {exc}")
                except (DatabaseError, psycopg.Error):
                    counts["blocked"] += 1
                    self.stderr.write(f"Workspace {workspace} blocked by database guard.")
        self.stdout.write(str(counts))
        if counts["blocked"] or counts["billing_paused"]:
            raise CommandError("Some workspaces require ownership or billing reconciliation.")
