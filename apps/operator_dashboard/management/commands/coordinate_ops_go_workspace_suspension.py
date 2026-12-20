import os
from uuid import UUID

import psycopg
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from apps.operator_dashboard.go_hold_publisher import HoldPublicationUnavailable
from apps.operator_dashboard.go_workspace_hold_publisher import coordinate_workspace_suspension


class Command(BaseCommand):
    help = "Coordinate a pre-authorized workspace suspension against a pinned Go target."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", required=True, type=UUID)
        parser.add_argument("--request", required=True, type=UUID)
        parser.add_argument("--target", required=True, type=UUID)
        parser.add_argument("--delivery-epoch", required=True, type=int)

    def handle(self, *args, **options):
        dsn = os.getenv("HOOKSTRIDE_OPS_GO_WORKSPACE_PUBLISHER_DSN")
        if os.getenv("HOOKSTRIDE_OPS_GO_WORKSPACE_PUBLISHER_ENABLED") != "1" or not dsn:
            raise CommandError("The dedicated Go workspace coordinator is not configured.")
        try:
            with psycopg.connect(dsn, connect_timeout=3, autocommit=True) as target:
                version = coordinate_workspace_suspension(
                    target, workspace_id=options["workspace"], request_id=options["request"],
                    target_id=options["target"], delivery_epoch=options["delivery_epoch"],
                )
        except HoldPublicationUnavailable as exc:
            raise CommandError(str(exc)) from None
        except (psycopg.Error, DatabaseError, ValueError):
            raise CommandError(
                "Workspace suspension is unconfirmed; reconcile the same request ID."
            ) from None
        self.stdout.write(f"Both database fences confirmed (version {version}); not fleet proof.")
