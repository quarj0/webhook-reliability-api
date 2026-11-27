import os
from uuid import UUID

import psycopg
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from apps.controlplane.go_delivery_sync import delivery_config_key
from apps.controlplane.go_history_key import history_key_digest
from apps.controlplane.go_inbound_sync import inbound_config_key
from apps.controlplane.go_project_sync import ProjectSyncConflict, sync_project


class Command(BaseCommand):
    help = "Refresh the Go intake configuration for one dedicated staging project."

    def add_arguments(self, parser):
        parser.add_argument("--project", type=UUID, required=True)
        parser.add_argument("--enable-delivery", action="store_true")

    def handle(self, *args, **options):
        dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL", "").strip()
        if not dsn:
            raise CommandError("Set HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL.") from None

        project_id = options["project"]
        history_token = os.environ.get("HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN", "")
        try:
            history_key = history_key_digest(history_token, project_id) if history_token else None
            encoded_inbound = os.environ.get("HOOKSTRIDE_GO_INBOUND_CONFIG_KEY", "")
            inbound_key = inbound_config_key(encoded_inbound) if encoded_inbound else None
        except ValueError as exc:
            raise CommandError(str(exc)) from None
        key = None
        if options["enable_delivery"]:
            try:
                key = delivery_config_key(os.environ.get("HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY", ""))
            except ValueError as exc:
                raise CommandError(str(exc)) from None
        try:
            password = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_PASSWORD")
            connection_options = {"password": password} if password else {}
            with psycopg.connect(dsn, connect_timeout=5, **connection_options) as target:
                result = sync_project(target, project_id, key, history_key, inbound_key)
        except ProjectSyncConflict as exc:
            raise CommandError(str(exc)) from None
        except DatabaseError, psycopg.Error:
            raise CommandError(
                "Go configuration sync failed. Check both databases and the Go schema."
            ) from None

        if result.disabled_reason:
            raise CommandError(result.disabled_reason)
        self.stdout.write(
            f"Refreshed Go intake configuration for {project_id} "
            f"({len(result.keys)} active keys, {len(result.destinations)} active destinations, "
            f"{len(result.delivery)} configured for delivery)."
        )
