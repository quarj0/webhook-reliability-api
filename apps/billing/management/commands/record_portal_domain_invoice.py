import re
from datetime import timedelta
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.billing.models import PortalDomainTerm
from apps.billing.workspace_entitlements import commercial_plan
from apps.controlplane.models import WorkspaceAuditEvent
from apps.webhooks.models import Account


class Command(BaseCommand):
    help = "Record a verified paid USD 5 annual Flex domain invoice, or revoke it on refund."

    def add_arguments(self, parser):
        parser.add_argument("workspace_id", type=UUID)
        parser.add_argument("invoice_reference")
        action = parser.add_mutually_exclusive_group(required=True)
        action.add_argument("--paid-at")
        action.add_argument("--revoke", action="store_true")

    @transaction.atomic
    def handle(self, *args, **options):
        workspace = Account.objects.select_for_update().filter(pk=options["workspace_id"]).first()
        ref = options["invoice_reference"]
        if not workspace or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}", ref):
            raise CommandError("Expected a workspace and an opaque verified invoice reference.")
        now = timezone.now()
        terms = PortalDomainTerm.objects.filter(workspace=workspace, revoked_at=None)
        if options["revoke"]:
            term = terms.filter(invoice_reference=ref).first()
            if not term:
                raise CommandError("No matching active invoice.")
            term.revoked_at = now
            term.save(update_fields=["revoked_at"])
            action = "billing.portal_domain.revoked"
        else:
            paid = parse_datetime(options["paid_at"])
            if not paid or timezone.is_naive(paid) or paid > now:
                raise CommandError("Expected a timezone-aware payment timestamp in the past.")
            if commercial_plan(workspace.pk) != "flex":
                raise CommandError("The workspace must be on Flex.")
            expiry = paid + timedelta(days=365)
            if expiry <= now or terms.filter(valid_until__gt=paid, valid_from__lt=expiry).exists():
                raise CommandError("Expired or overlapping invoice term.")
            if PortalDomainTerm.objects.filter(invoice_reference=ref).exists():
                raise CommandError("Invoice already recorded.")
            term = PortalDomainTerm.objects.create(
                workspace=workspace, invoice_reference=ref, valid_from=paid, valid_until=expiry,
            )
            action = "billing.portal_domain.paid"
        WorkspaceAuditEvent.objects.create(account=workspace, action=action, subject=str(term.pk))
