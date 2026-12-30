"""Prepare missing Go project records without activating intake or delivery."""

import os
from uuid import UUID

import psycopg
from django.core.management.base import BaseCommand, CommandError

from apps.controlplane.go_fleet_preparation import (
    MAX_BATCH_SIZE,
    active_project_batches,
    prepare_inactive_batch,
)


class Command(BaseCommand):
    help = "Discover all active projects and optionally prepare inactive Go metadata."

    def add_arguments(self, parser):
        parser.add_argument("--batch-size", type=int, default=100)
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--expected-target-id", type=UUID)

    def handle(self, *args, **options):
        size = options["batch_size"]
        if not 1 <= size <= MAX_BATCH_SIZE:
            raise CommandError("Batch size must be between 1 and 500.")

        if not options["apply"]:
            count = sum(len(batch) for batch in active_project_batches(size))
            self.stdout.write(f"Discovered {count} active projects; dry run, no Go writes.")
            return

        expected = options["expected_target_id"]
        if expected is None:
            raise CommandError("Specify --expected-target-id with --apply.")
        dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL", "").strip()
        if not dsn:
            raise CommandError("Set HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL.")
        password = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_PASSWORD")
        connection_options = {"password": password} if password else {}
        scanned = inserted = 0

        try:
            with psycopg.connect(
                dsn, connect_timeout=5, autocommit=True, **connection_options,
            ) as target:
                with target.transaction():
                    target.execute("SET LOCAL statement_timeout = '5s'")
                    identity = target.execute(
                        "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
                    ).fetchone()
                    if identity != (expected,):
                        raise CommandError("Go target identity does not match.")
                for batch in active_project_batches(size):
                    inserted += prepare_inactive_batch(target, batch)
                    scanned += len(batch)
        except psycopg.Error:
            raise CommandError(
                "Go fleet preparation failed; completed batches remain inactive and retryable."
            ) from None

        self.stdout.write(
            f"Discovered {scanned} active projects; inserted {inserted} inactive records. "
            "No credentials, quota grants or execution authority were published."
        )
