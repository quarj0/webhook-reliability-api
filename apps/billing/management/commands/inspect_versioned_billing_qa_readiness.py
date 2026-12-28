"""Read-only readiness inspection for a separately approved disposable QA database."""

import json
import os
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection, transaction

from apps.billing.event_plan_free import free_period_runtime_ready
from apps.billing.operational_readiness import operational_evidence
from apps.billing.runtime_install_manifest import dormant_schema_digest
from apps.billing.runtime_preflight import _physical_target


class Command(BaseCommand):
    help = "Inspect exact isolated billing QA readiness; never grant, activate, or call providers."
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("--database-name", required=True)
        parser.add_argument("--workspace", required=True)
        parser.add_argument("--target", required=True)
        parser.add_argument("--runtime-manifest", required=True)

    def handle(self, *args, **options):
        config = connection.settings_dict
        database = options["database_name"]
        disposable_ci = (
            database.startswith("test_hookstride_ci")
            and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
            and config["HOST"] == "127.0.0.1" and str(config["PORT"]) == "55432"
        )
        if (
            connection.vendor != "postgresql"
            or database != config["NAME"]
            or not (database.startswith("hookstride_billing_qa") or disposable_ci)
        ):
            raise CommandError("An explicitly isolated billing QA database is required.")
        try:
            workspace, target = UUID(options["workspace"]), UUID(options["target"])
            manifest = options["runtime_manifest"]
            if not workspace.int or not target.int or manifest != dormant_schema_digest():
                raise ValueError
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute("SELECT current_database()")
                if (
                    cursor.fetchone() != (database,)
                    or _physical_target(cursor,manifest,target)!=target
                ):
                    raise ValueError
                evidence = operational_evidence(workspace,target,manifest)
                free_ready = free_period_runtime_ready(workspace,target,manifest)
        except (DatabaseError, OSError, RuntimeError, TypeError, ValueError):
            raise CommandError("Exact isolated current billing authority unavailable.") from None
        self.stdout.write(json.dumps({
            "review_only":True,
            "current_components":sorted(evidence.ready_components),
            "missing_components":sorted(evidence.missing),
            "source_compatible":evidence.source_compatible,
            "role_and_source_ready":evidence.role_and_source_ready,
            "free_preflight_ready":free_ready,
            "paid_activation":False,
            "sandbox_and_owner_approval_still_required":True,
        }, sort_keys=True, separators=(",",":")))
