"""Record an independently approved commercial contract, not a feature toggle."""

import re
import uuid

from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.billing.models import WorkspaceEnterpriseContract
from apps.controlplane.models import WorkspaceAuditEvent
from apps.webhooks.models import Account


class Command(BaseCommand):
    help = "Record or revoke an independently approved real Enterprise commercial agreement."

    def add_arguments(self, parser):
        parser.add_argument("workspace_id", type=uuid.UUID)
        action = parser.add_mutually_exclusive_group(required=True)
        action.add_argument("--approve-reference")
        action.add_argument("--revoke-reference")
        parser.add_argument("--valid-from")
        parser.add_argument("--valid-until")
        parser.add_argument("--project-limit", type=int)
        parser.add_argument("--retention-days", type=int)
        parser.add_argument("--replace", action="store_true")

    @transaction.atomic
    def handle(self, *args, **options):
        ref = options.get("approve_reference") or options.get("revoke_reference")
        if not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}", ref):
            raise CommandError("Supply an opaque approved commercial agreement reference.")
        try:
            workspace = Account.objects.select_for_update().get(
                pk=options["workspace_id"],
                is_active=True,
            )
        except Account.DoesNotExist as exc:
            raise CommandError("Active workspace not found.") from exc
        current = (
            WorkspaceEnterpriseContract.objects.select_for_update()
            .filter(
                workspace=workspace,
                status=WorkspaceEnterpriseContract.Status.APPROVED,
            )
            .first()
        )
        slots = options.get("project_limit")
        if slots is not None and (not 10 <= slots <= 50 or options.get("revoke_reference")):
            raise CommandError("Specify 10 to 50 project slots only on approval.")
        days = options.get("retention_days")
        if days is not None and (not 7 <= days <= 360 or options.get("revoke_reference")):
            raise CommandError("Specify 7 to 360 retention days only on approval.")
        if options.get("revoke_reference"):
            if options.get("valid_from") or options.get("valid_until") or options["replace"]:
                raise CommandError("Revocation only accepts the exact current reference.")
            if not current or current.reference != ref:
                raise CommandError("Current approved contract reference does not match.")
            current.status = WorkspaceEnterpriseContract.Status.REVOKED
            current.save(update_fields=["status", "status_changed_at"])
            action = "billing.enterprise_contract.revoked"
            record = current
        else:
            try:
                start = parse_datetime(options.get("valid_from") or "")
                end = parse_datetime(options.get("valid_until") or "")
            except ValueError as exc:
                raise CommandError("Use valid timezone-aware agreement timestamps.") from exc
            now = timezone.now()
            if (
                not start
                or not end
                or timezone.is_naive(start)
                or timezone.is_naive(end)
                or start >= end
                or end <= now
            ):
                raise CommandError("Use an explicit valid commercial agreement period.")
            if current and not options["replace"]:
                raise CommandError("A current record exists; confirm replacement explicitly.")
            if current and start > now:
                raise CommandError(
                    "Do not supersede an existing agreement before the replacement starts."
                )
            if current:
                current.status = WorkspaceEnterpriseContract.Status.SUPERSEDED
                current.save(update_fields=["status", "status_changed_at"])
            try:
                with transaction.atomic():
                    record = WorkspaceEnterpriseContract.objects.create(
                        workspace=workspace,
                        reference=ref,
                        valid_from=start,
                        valid_until=end,
                        project_limit=slots,
                        retention_days=days,
                    )
            except IntegrityError as exc:
                raise CommandError("Commercial agreement reference is already recorded.") from exc
            action = "billing.enterprise_contract.approved"
        WorkspaceAuditEvent.objects.create(
            account=workspace,
            action=action,
            subject=str(record.pk),
            metadata={
                "valid_from": record.valid_from.isoformat(),
                "project_limit": record.project_limit,
                "retention_days": record.retention_days,
                "valid_until": record.valid_until.isoformat(),
            },
        )
        self.stdout.write("Canonical Enterprise commercial agreement updated.")
