import os
from uuid import UUID

import psycopg
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from apps.billing.go_escrow import GoEscrowConflict, reconcile_open_usage
from apps.billing.models import WorkspaceGoAllocation


class Command(BaseCommand):
    help = "Publish metered usage for one Go allocation without settling it."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", required=True, type=UUID)
        parser.add_argument("--allocation", required=True, type=UUID)

    def handle(self, *args, **options):
        dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL", "").strip()
        if not dsn:
            raise CommandError("Configure the authoritative Go database before reconciling usage.")
        password = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_PASSWORD")
        connection_options = {"password": password} if password else {}
        try:
            with psycopg.connect(dsn, connect_timeout=5, **connection_options) as target:
                allocation = reconcile_open_usage(
                    target, workspace_id=options["workspace"], allocation_id=options["allocation"],
                )
        except GoEscrowConflict as exc:
            raise CommandError(str(exc)) from None
        except psycopg.Error, DatabaseError, WorkspaceGoAllocation.DoesNotExist:
            raise CommandError("Go usage reconciliation failed. Retry the request.") from None
        accepted = allocation.consumed
        if accepted is None:
            accepted = allocation.observed_consumed
        self.stdout.write(f"Go allocation {allocation.pk} has {accepted} reconciled events.")
