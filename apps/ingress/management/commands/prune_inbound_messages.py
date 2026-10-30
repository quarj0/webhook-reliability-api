"""Remove expired upstream payload records once their deliveries have been pruned."""

from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.ingress.models import IncomingMessage


class Command(BaseCommand):
    help = "Remove expired unreferenced inbound webhook messages."

    def add_arguments(self, parser):
        parser.add_argument(
            "--days", type=int, default=settings.WEBHOOK_EVENT_RETENTION_DAYS
        )
        parser.add_argument("--batch-size", type=int, default=500)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        days = options["days"]
        batch_size = options["batch_size"]
        if days < 1 or batch_size < 1:
            raise CommandError("--days and --batch-size must both be positive.")

        cutoff = timezone.now() - timedelta(days=days)
        eligible = IncomingMessage.objects.filter(
            created_at__lt=cutoff, deliveries__isnull=True
        ).order_by("created_at")
        if options["dry_run"]:
            self.stdout.write(f"Would delete {eligible.count()} expired inbound message(s).")
            return

        count = 0
        while True:
            ids = list(eligible.values_list("pk", flat=True)[:batch_size])
            if not ids:
                break
            deleted, details = IncomingMessage.objects.filter(pk__in=ids).delete()
            count += details.get("ingress.IncomingMessage", 0)
        self.stdout.write(
            self.style.SUCCESS(f"Deleted {count} expired inbound message(s).")
        )
