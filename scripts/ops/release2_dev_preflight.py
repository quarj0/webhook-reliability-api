"""Read-only Release 2 diagnostic; run inside the *development* config-sync container.

Usage: python manage.py shell -c 'exec(__import__("sys").stdin.read())' < this_file
Never prints credentials, customer IDs, email addresses or event payloads.
This is a point-in-time inventory, not a commissioning or drain authorization.
"""

import os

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
            pk: (active and account_active, epoch)
            for pk, active, account_active, epoch in Project.objects.values_list(
                "pk", "is_active", "account__is_active", "django_admission_epoch",
            )
        }
        projects = {pk: epoch for pk, (active, epoch) in registry.items() if active}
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
            identity = target.execute(
                "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
            ).fetchone()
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
            for table in ("events", "delivery_outbox", "monthly_usage", "workspace_intake_grants"):
                # All identifiers are static, never derived from user input.
                count = target.execute(
                    f"SELECT count(*) FROM hookstride_data.{table}"
                ).fetchone()[0]
                print(f"Go {table} rows:", count)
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
