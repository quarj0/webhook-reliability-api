"""Prune only expired local preview state, never incoming events or quotas."""

from django.core.management.base import BaseCommand

from apps.ingress.local_forwarding import prune_expired_sessions


class Command(BaseCommand):
    help = "Delete stopped/expired/idle local sessions and their preview queue (500 per run)."

    def handle(self, *args, **options):
        self.stdout.write(f"Deleted {prune_expired_sessions()} local sessions.")
