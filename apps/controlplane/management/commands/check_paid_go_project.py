import json
import os
from dataclasses import asdict
from uuid import UUID

import psycopg
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from apps.billing.go_escrow import GoEscrowConflict
from apps.controlplane.go_paid_capability import inspect_paid_go_project


class Command(BaseCommand):
    help = "Check an existing paid Go project grant without authorizing or changing delivery."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", required=True, type=UUID)
        parser.add_argument("--allocation", required=True, type=UUID)
        parser.add_argument("--project", required=True, type=UUID)

    def handle(self, *args, **options):
        dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL", "").strip()
        if not dsn:
            raise CommandError("Configure the authoritative Go database before checking its grant.")
        password = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_PASSWORD")
        credentials = {"password": password} if password else {}
        try:
            with psycopg.connect(dsn, connect_timeout=5, **credentials) as target:
                evidence = inspect_paid_go_project(
                    target,
                    workspace_id=options["workspace"],
                    allocation_id=options["allocation"],
                    project_id=options["project"],
                )
        except GoEscrowConflict as exc:
            raise CommandError(str(exc)) from None
        except (psycopg.Error, DatabaseError):
            raise CommandError("Could not verify paid Go grant evidence.") from None
        self.stdout.write(json.dumps(asdict(evidence), sort_keys=True))
