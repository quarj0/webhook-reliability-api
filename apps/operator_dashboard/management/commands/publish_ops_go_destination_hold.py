import os
from uuid import UUID

import psycopg
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from apps.operator_dashboard.go_hold_publisher import (
    HoldPublicationUnavailable,
    publish_destination_hold,
)


class Command(BaseCommand):
    help = "Publish one Go destination pause or resume and record its database fence receipt."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", required=True, type=UUID)
        parser.add_argument("--request", required=True, type=UUID)
        parser.add_argument("--target", required=True, type=UUID)
        parser.add_argument("--delivery-epoch", required=True, type=int)

    def handle(self, *args, **options):
        dsn = os.getenv("HOOKSTRIDE_OPS_GO_HOLD_PUBLISHER_DSN")
        if os.getenv("HOOKSTRIDE_OPS_GO_HOLD_PUBLISHER_ENABLED") != "1" or not dsn:
            raise CommandError("The dedicated Go Ops publisher is not configured.")
        try:
            with psycopg.connect(dsn, connect_timeout=3, autocommit=True) as target:
                version = publish_destination_hold(
                    target, workspace_id=options["workspace"], request_id=options["request"],
                    target_id=options["target"], delivery_epoch=options["delivery_epoch"],
                )
        except HoldPublicationUnavailable as exc:
            raise CommandError(str(exc)) from None
        except (psycopg.Error, DatabaseError, ValueError):
            raise CommandError(
                "Go Ops fence could not be confirmed; reconcile the same request ID."
            ) from None
        self.stdout.write(
            f"Database fence action confirmed (version {version}); "
            "previously permitted work may still run."
        )
