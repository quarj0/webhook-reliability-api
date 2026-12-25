"""Operator-only reconciler; no provider token is read by merchant endpoints."""

import os

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.customer_portal.domain_edge import edge_key
from apps.customer_portal.domain_lifecycle import (
    STATE,
    configured_target,
    confirm_absent,
    reconcile_one,
)
from apps.customer_portal.domain_models import PortalDomain
from apps.customer_portal.domain_provider import CloudflareProvider, ProviderError


class Command(BaseCommand):
    help = "Reconcile due customer portal hostnames in a dedicated Cloudflare SaaS zone."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=50)
        parser.add_argument(
            "--confirm-absent", help="Explicitly retire a settled uncertain create."
        )

    def handle(self, *args, **options):
        if not configured_target() or not edge_key():
            raise CommandError("Portal hostname infrastructure is not commissioned.")
        try:
            cap = int(os.getenv("HOOKSTRIDE_PORTAL_DOMAIN_PROVIDER_CAP", "100"))
            limit = options["limit"]
            if not 1 <= cap <= 50000 or not 1 <= limit <= 250:
                raise ValueError
            provider = CloudflareProvider(
                os.getenv("HOOKSTRIDE_PORTAL_DOMAIN_ZONE_ID", ""),
                os.getenv("HOOKSTRIDE_PORTAL_DOMAIN_API_TOKEN", ""),
            )
        except ValueError:
            raise CommandError("Portal DNS provider configuration is not valid.") from None
        try:
            if options["confirm_absent"]:
                try:
                    confirm_absent(options["confirm_absent"], provider)
                except PortalDomain.DoesNotExist, ProviderError, ValueError:
                    raise CommandError("Uncertain hostname removal was not confirmed.") from None
                self.stdout.write("Confirmed absence and retired local reservation.")
                return
            ids = list(
                PortalDomain.objects.exclude(state=STATE.RETIRED)
                .filter(next_check_at__lte=timezone.now())
                .order_by("next_check_at", "pk")
                .values_list("pk", flat=True)[:limit]
            )
            for row_id in ids:
                reconcile_one(row_id, provider, cap)
            self.stdout.write(f"Reconciled {len(ids)} portal hostname records.")
        finally:
            provider.close()
