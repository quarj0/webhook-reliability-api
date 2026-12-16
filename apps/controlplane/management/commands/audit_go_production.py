"""Read-only production handoff inventory; never grants delivery authority."""

import json
import os
from collections import Counter
from datetime import UTC
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import Count, Q
from django.utils import timezone

from apps.billing.go_escrow import GoEscrowConflict, _free_balance, _paid_balance
from apps.billing.models import WorkspaceGoAllocation
from apps.billing.workspace_entitlements import active_paid_subscriptions
from apps.controlplane.go_delivery_sync import delivery_config_key
from apps.controlplane.go_fleet_commission import _configuration
from apps.controlplane.go_inbound_sync import inbound_config_key
from apps.controlplane.models import ProjectSubscription
from apps.events.django_admission import _workspace_drain_counts
from apps.webhooks.models import Account, Project


class Command(BaseCommand):
    help = "Inspect the shared database and initial Go handoff blockers without writes."

    def add_arguments(self, parser):
        parser.add_argument("--expected-database", required=True)
        parser.add_argument("--expected-target-id", type=UUID)

    def handle(self, *args, **options):
        if connection.vendor != "postgresql":
            raise CommandError("The production handoff audit requires PostgreSQL.")
        expected = options["expected_target_id"]
        try:
            keys = (
                delivery_config_key(os.getenv("HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY", "")),
                inbound_config_key(os.getenv("HOOKSTRIDE_GO_INBOUND_CONFIG_KEY", "")),
            )
        except ValueError:
            keys = None

        with transaction.atomic(durable=True):
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                cursor.execute("SET LOCAL statement_timeout = '10s'")
                cursor.execute("SELECT current_database()")
                if cursor.fetchone()[0] != options["expected_database"]:
                    raise CommandError("Connected database does not match the expected database.")
                cursor.execute(
                    """SELECT to_regclass('public.webhooks_project') IS NOT NULL,
                              to_regclass('hookstride_data.workspace_escrow_authority')
                                  IS NOT NULL,
                              to_regclass('hookstride_data.compatible_delivery_logins')
                                  IS NOT NULL"""
                )
                django_present, go_present, guards_present = cursor.fetchone()
                if not django_present:
                    raise CommandError("The control-plane schema is absent.")
                identity = None
                go_active = None
                go_pending = None
                if go_present:
                    cursor.execute(
                        """SELECT id FROM hookstride_data.workspace_escrow_authority
                           WHERE singleton"""
                    )
                    row = cursor.fetchone()
                    identity = row[0] if row else None
                    if expected is not None and identity != expected:
                        raise CommandError("Go authority identity does not match.")
                    cursor.execute(
                        """SELECT count(*) FILTER (WHERE active)
                           FROM hookstride_data.projects"""
                    )
                    go_active = cursor.fetchone()[0]
                    cursor.execute("SELECT count(*) FROM hookstride_data.delivery_outbox")
                    go_pending = cursor.fetchone()[0]
                elif expected is not None:
                    raise CommandError("The pinned Go schema is absent.")

            active = Project.objects.filter(is_active=True, account__is_active=True)
            counts = active.aggregate(
                active=Count("pk"),
                fenced=Count("pk", filter=Q(django_admission_epoch__isnull=False)),
            )
            workspaces = Account.objects.filter(
                is_active=True, projects__is_active=True,
            ).distinct().order_by("pk")
            blockers = Counter()
            eligible = 0
            scanned = 0
            now = timezone.now().astimezone(UTC)

            for workspace_id in workspaces.values_list("pk", flat=True).iterator(chunk_size=100):
                scanned += 1
                scope = list(active.filter(account_id=workspace_id).values_list(
                    "pk", flat=True,
                )[:201])
                reasons = set()
                if len(scope) > 200:
                    reasons.add("workspace_scope")
                if Project.objects.filter(
                    account_id=workspace_id, django_admission_epoch__isnull=False,
                ).exists():
                    reasons.add("existing_admission_fence")
                if WorkspaceGoAllocation.objects.filter(
                    workspace_id=workspace_id, consumed__isnull=True,
                ).exists():
                    reasons.add("existing_allocation")
                if not _workspace_drain_counts(workspace_id).drained:
                    reasons.add("django_delivery_not_drained")
                if ProjectSubscription.objects.filter(
                    project__account_id=workspace_id,
                    provider__in=(
                        ProjectSubscription.Provider.RAPIDAPI,
                        ProjectSubscription.Provider.JOJAPI,
                    ),
                ).exists():
                    reasons.add("external_billing")
                subscriptions = list(active_paid_subscriptions(workspace_id, now=now)[:2])
                try:
                    if len(subscriptions) > 1:
                        reasons.add("multiple_paid_subscriptions")
                    else:
                        available = (
                            _paid_balance(subscriptions[0], now)[0] if subscriptions
                            else _free_balance(workspace_id, now)
                        )
                        if available <= 0:
                            reasons.add("no_spendable_allowance")
                except GoEscrowConflict:
                    reasons.add("unsupported_billing_balance")
                if keys is None:
                    reasons.add("configuration_keys_unavailable")
                elif len(scope) <= 200:
                    for project_id in scope:
                        try:
                            _configuration(project_id, *keys, initial=True)
                        except (GoEscrowConflict, ValueError):
                            reasons.add("unsupported_project_configuration")
                blockers.update(reasons)
                if not reasons:
                    eligible += 1

        self.stdout.write(json.dumps({
            "mode": "read_only_initial_handoff_inventory",
            "shared_go_schema_present": go_present,
            "go_target_identity": str(identity) if identity is not None else None,
            "go_target_pin_verified": expected is not None and identity == expected,
            "authority_contract_present": guards_present,
            "go_active_projects": go_active,
            "go_outbox_rows": go_pending,
            "active_projects": counts["active"],
            "fenced_active_projects": counts["fenced"],
            "workspaces_scanned": scanned,
            "workspaces_without_detected_initial_blockers": eligible,
            "blocker_counts": dict(sorted(blockers.items())),
            "authorizes_commissioning": False,
        }, sort_keys=True))
