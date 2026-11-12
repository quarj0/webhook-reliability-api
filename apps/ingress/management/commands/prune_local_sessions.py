"""Prune only expired local preview state, never incoming events or quotas."""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from apps.ingress.local_forwarding import IDLE_SECONDS
from apps.ingress.models import LocalForwardingSession


class Command(BaseCommand):
    help = "Delete stopped/expired/idle local sessions and their preview queue (500 per run)."

    def handle(self, *args, **options):
        now = timezone.now()
        ids = list(
            LocalForwardingSession.objects.filter(
                Q(revoked_at__isnull=False)
                | Q(expires_at__lte=now)
                | Q(last_seen_at__lte=now - timedelta(seconds=IDLE_SECONDS))
            )
            .order_by("expires_at")
            .values_list("pk", flat=True)[:500]
        )
        LocalForwardingSession.objects.filter(pk__in=ids).delete()
        self.stdout.write(f"Deleted {len(ids)} local sessions.")
