import os
from uuid import UUID

import psycopg
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from apps.billing.go_escrow import GoEscrowConflict, seal_and_reconcile
from apps.billing.models import WorkspaceGoAllocation


class Command(BaseCommand):
    help = "Seal and reconcile one Go allocation queued by confirmed refund reconciliation."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", required=True, type=UUID)
        parser.add_argument("--allocation", required=True, type=UUID)

    def handle(self, *args, **options):
        workspace_id, allocation_id = options["workspace"], options["allocation"]
        if not WorkspaceGoAllocation.objects.filter(
            pk=allocation_id, workspace_id=workspace_id, refund_seal_requested_at__isnull=False,
        ).exists():
            raise CommandError("No refund seal request exists for this workspace and allocation.")

        dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL", "").strip()
        if not dsn:
            raise CommandError("Configure the authoritative Go database before sealing.")
        password = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_PASSWORD")
        connection_options = {"password": password} if password else {}
        try:
            with psycopg.connect(dsn, connect_timeout=5, **connection_options) as target:
                allocation = seal_and_reconcile(
                    target, workspace_id=workspace_id, allocation_id=allocation_id,
                )
        except GoEscrowConflict as exc:
            raise CommandError(str(exc)) from None
        except psycopg.Error, DatabaseError, WorkspaceGoAllocation.DoesNotExist:
            raise CommandError(
                "Refund seal could not settle. The request can be retried."
            ) from None
        self.stdout.write(
            f"Sealed Go allocation {allocation.pk}. Reconciled {allocation.consumed} events."
        )
