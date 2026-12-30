"""Publish independently negotiated terms for DEV payment testing."""
import re
from datetime import timedelta
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.billing.custom_offers import available, terms
from apps.billing.models import CustomOffer
from apps.billing.views import usd_checkout_scope
from apps.controlplane.models import WorkspaceAuditEvent


class Command(BaseCommand):
    help = "Publish a signed-off Custom price for one project, without granting access."

    def add_arguments(self, parser):
        parser.add_argument("project", type=UUID)
        parser.add_argument("--reference", required=True)
        for key in ("usd-cents", "event-units", "retention-days", "project-limit"):
            parser.add_argument("--" + key, type=int, required=True)

    @transaction.atomic
    def handle(self, *args, **options):
        if not usd_checkout_scope():
            raise CommandError("Only available in the DEV sandbox.")
        ref = options["reference"]
        if not re.fullmatch(r"[a-zA-Z0-9._-]{1,120}", ref):
            raise CommandError("Expected an opaque approval reference.")
        offer = CustomOffer(
            project_id=options["project"], reference=ref,
            expires_at=timezone.now() + timedelta(days=7),
            usd_cents=options["usd_cents"], event_units=options["event_units"],
            retention_days=options["retention_days"], project_limit=options["project_limit"],
        )
        offer.full_clean(exclude=["reserved_quote", "contract"])
        offer.save()
        if not available(offer.project).filter(pk=offer.pk).exists():
            raise CommandError("Invalid Custom terms or inactive project.")
        WorkspaceAuditEvent.objects.create(
            account_id=offer.project.account_id, action="billing.custom_offer.approved",
            subject=str(offer.pk), metadata=terms(offer),
        )
