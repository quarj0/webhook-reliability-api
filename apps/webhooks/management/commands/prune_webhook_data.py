from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.webhooks.models import Event


class Command(BaseCommand):
    help = "Delete terminal webhook events older than the configured retention window."

    def add_arguments(self, parser):
        parser.add_argument(
            "--days",
            type=int,
            default=settings.WEBHOOK_EVENT_RETENTION_DAYS,
            help="Retention window in days.",
        )
        parser.add_argument("--batch-size", type=int, default=500)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        days = options["days"]
        batch_size = options["batch_size"]
        if days < 1:
            raise CommandError("--days must be at least 1.")
        if batch_size < 1:
            raise CommandError("--batch-size must be at least 1.")

        cutoff = timezone.now() - timedelta(days=days)
        queryset = Event.objects.filter(
            status__in=[Event.Status.DELIVERED, Event.Status.FAILED],
            created_at__lt=cutoff,
        ).order_by("created_at")
        total = queryset.count()

        if options["dry_run"]:
            self.stdout.write(
                f"Would delete {total} terminal event(s) created before {cutoff.isoformat()}."
            )
            return

        deleted_events = 0
        while True:
            ids = list(queryset.values_list("id", flat=True)[:batch_size])
            if not ids:
                break
            deleted, details = Event.objects.filter(id__in=ids).delete()
            deleted_events += details.get("webhooks.Event", 0)

        self.stdout.write(
            self.style.SUCCESS(
                f"Deleted {deleted_events} terminal event(s) older than {days} day(s)."
            )
        )
