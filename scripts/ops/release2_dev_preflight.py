"""Read-only Release 2 diagnostic; run inside the *development* config-sync container.

Usage: python manage.py shell -c 'exec(__import__("sys").stdin.read())' < this_file
Never prints credentials, customer IDs, email addresses or event payloads.
This is a point-in-time inventory, not a commissioning or drain authorization.
"""

import os
import re

import psycopg
from django.db import connection, transaction
from django.db.models import Count, Q

from apps.billing.models import WorkspaceGoAllocation
from apps.webhooks.models import Event, Project


def main():
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute("SET LOCAL statement_timeout = '10s'")
        registry = {
            pk: (active, account_active, epoch)
            for pk, active, account_active, epoch in Project.objects.values_list(
                "pk", "is_active", "account__is_active", "django_admission_epoch",
            )
        }
        projects = {
            pk: epoch for pk, (active, account_active, epoch) in registry.items()
            if active and account_active
        }
        drain = Event.objects.aggregate(
            pending=Count("pk", filter=Q(status=Event.Status.PENDING)),
            delivering=Count("pk", filter=Q(status=Event.Status.DELIVERING)),
            leases=Count(
                "pk",
                filter=Q(delivery_lease_id__isnull=False)
                | Q(delivery_lease_until__isnull=False),
            ),
            unknown=Count("pk", filter=~Q(status__in=Event.Status.values)),
        )
        unsettled = WorkspaceGoAllocation.objects.filter(consumed__isnull=True).count()

    print("Active control projects:", len(projects))
    print("Fenced active projects:", sum(epoch is not None for epoch in projects.values()))
    print("Django delivery inventory:", drain)
    print("Unsettled Go allocations:", unsettled)
    flags = (
        "HOOKSTRIDE_GO_FLEET_TARGET_ID",
        "HOOKSTRIDE_GO_FLEET_WORKER_LOGIN",
        "HOOKSTRIDE_GO_FLEET_LEGACY_LOGIN",
        "HOOKSTRIDE_GO_FLEET_PUBLISHER_LOGIN",
        "HOOKSTRIDE_GO_DELIVERY_PROJECT_ID",
        "HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS",
        "HOOKSTRIDE_GO_DASHBOARD_PROJECT_ID",
        "HOOKSTRIDE_GO_FLEET_HISTORY_KEY",
        "HOOKSTRIDE_GO_WORKER_DATABASE_PASSWORD",
        "HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY",
        "HOOKSTRIDE_GO_INBOUND_CONFIG_KEY",
        "WEBHOOK_INGRESS_ENCRYPTION_KEY",
        "WEBHOOK_EGRESS_PROXY",
    )
    for name in flags:
        print(name, "SET" if os.getenv(name) else "UNSET")

    dsn = os.getenv("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL")
    if not dsn:
        print("Go sync database: NOT CONFIGURED")
        return
    password = os.getenv("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_PASSWORD")
    kwargs = {"password": password} if password else {}
    try:
        with psycopg.connect(
            dsn, connect_timeout=5,
            options="-c default_transaction_read_only=on -c statement_timeout=10000",
            **kwargs,
        ) as target:
            database, owner = target.execute(
                """SELECT current_database(), current_user = session_user AND current_user = (
                       SELECT pg_get_userbyid(relowner) FROM pg_class
                       WHERE oid='hookstride_data.projects'::regclass
                   )"""
            ).fetchone()
            if database != "hookstride_go_staging":
                print("STOP: target is not the expected development Go database.")
                return
            print("Go schema owner connection:", owner)
            identity = target.execute(
                "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
            ).fetchone()
            authority_pin = str(identity[0]) if identity else "NONE"
            print("Development authority pin (non-secret):", authority_pin)
            pin = os.getenv("HOOKSTRIDE_GO_FLEET_TARGET_ID")
            print("Go authority exists:", bool(identity))
            print("Go authority matches configured pin:", bool(
                identity and pin and str(identity[0]) == pin
            ))
            # The historical pilot may predate the authority columns.
            rows = target.execute(
                """SELECT id, active,
                          (to_jsonb(p)->>'delivery_authority_handoff_epoch')::uuid
                   FROM hookstride_data.projects p"""
            ).fetchall()
            print("Total Go project records:", len(rows))
            print("Go records matching archived control projects:", sum(
                pk in registry and not registry[pk][0] for pk, _, _ in rows
            ))
            print("Go records absent from control registry:", sum(
                pk not in registry for pk, _, _ in rows
            ))
            archived_match = all(
                not active and pk in registry and not registry[pk][0]
                and registry[pk][2] is None and epoch is None
                for pk, active, epoch in rows
            )
            tables = (
                "events", "delivery_outbox", "monthly_usage", "workspace_intake_grants",
                "acceptance_receipts", "inbound_receipts", "managed_inbound_authority",
                "workspace_intake_projects", "inbound_source_configs", "dashboard_read_keys",
            )
            counts = {}
            for table in tables:
                # All identifiers are static, never derived from user input.
                counts[table] = target.execute(
                    f"SELECT count(*) FROM hookstride_data.{table}"
                ).fetchone()[0]
                print(f"Go {table} rows:", counts[table])
            live_keys = target.execute(
                """SELECT count(*) FROM hookstride_data.api_keys WHERE revoked_at IS NULL
                   AND (expires_at IS NULL OR expires_at > statement_timestamp())"""
            ).fetchone()[0]
            print("Live Go API keys:", live_keys)
            installed, partial = target.execute(
                """SELECT to_regclass('hookstride_data.fleet_bootstrap_v1') IS NOT NULL,
                          to_regclass('hookstride_data.compatible_delivery_logins') IS NOT NULL"""
            ).fetchone()
            print("Fleet bootstrap marker exists:", installed)
            print("Inert inventory eligible for initial bootstrap:", (
                bool(identity) and owner and archived_match and not any(counts.values())
                and not live_keys and not installed and not partial and not unsettled
            ))
            print("History root valid:", bool(re.fullmatch(
                r"[0-9a-f]{64}", os.getenv("HOOKSTRIDE_GO_FLEET_HISTORY_KEY", ""),
            )))
            print("Worker secret length valid:", (
                len(os.getenv("HOOKSTRIDE_GO_WORKER_DATABASE_PASSWORD", "")) >= 32
            ))
            print("Note: worker drain and actual deployment credentials require separate checks.")
            rows = [row for row in rows if row[0] in projects]
            print("Matching Go project records:", len(rows))
            print("Active Go project records:", sum(active for _, active, _ in rows))
            print("Active Go projects matching Django fence:", sum(
                active and epoch is not None and projects[project_id] == epoch
                for project_id, active, epoch in rows
            ))
            print("Active Go projects without handoff:", sum(
                active and epoch is None for _, active, epoch in rows
            ))
    except psycopg.Error as exc:
        print("Go read-only inventory unavailable:", type(exc).__name__)


main()
