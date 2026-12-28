"""Run the global bounded credit hold lifecycle on the pinned Go authority."""

import os
from uuid import UUID

import psycopg
from django.core.management.base import BaseCommand, CommandError

from apps.billing.credit_hold_sweep import run_credit_hold_sweep
from apps.billing.go_escrow import GoEscrowConflict, _target_identity


class Command(BaseCommand):
    help = "Fund or expire already accepted credit holds on the commissioned Go target."

    def add_arguments(self, parser):
        parser.add_argument("--expected-target-id", required=True, type=UUID)

    def handle(self, *args, **options):
        dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL", "")
        if not dsn:
            raise CommandError("A pinned Go sync database is required.")
        kwargs = {}
        if password := os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_PASSWORD"):
            kwargs["password"] = password
        try:
            with psycopg.connect(dsn, autocommit=True, connect_timeout=5, **kwargs) as target:
                if _target_identity(target) != options["expected_target_id"]:
                    raise CommandError("Go credit hold target identity does not match.")
                if not target.execute("""
                    SELECT current_user=session_user AND current_user=(
                        SELECT pg_get_userbyid(relowner) FROM pg_class
                        WHERE oid='hookstride_data.credit_hold_runtime'::regclass
                    ) AND current_setting('session_replication_role')='origin'
                """).fetchone()[0]:
                    raise CommandError("Go credit hold runtime authority does not match.")
                target.execute("SET statement_timeout='10s'")
                ready = run_credit_hold_sweep(target, options["expected_target_id"])
        except GoEscrowConflict as exc:
            raise CommandError(str(exc)) from None
        except psycopg.Error as exc:
            raise CommandError(f"Go credit hold sweep failed (SQLSTATE {exc.sqlstate}).") from None
        self.stdout.write(
            "Credit hold admission ready." if ready
            else "Credit hold admission unavailable; existing holds swept."
        )
