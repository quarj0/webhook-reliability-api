"""Remove expired upstream payload records once their deliveries have been pruned."""

from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.ingress.models import IncomingMessage, IncomingReceipt


class Command(BaseCommand):
    help = "Remove expired unreferenced inbound webhook messages."

    def add_arguments(self, parser):
        parser.add_argument(
            "--days", type=int, default=settings.WEBHOOK_EVENT_RETENTION_DAYS
        )
        parser.add_argument("--batch-size", type=int, default=500)
        parser.add_argument(
            "--receipt-days",
            type=int,
            default=settings.WEBHOOK_INGRESS_RECEIPT_RETENTION_DAYS,
            help="Longer retention for payload-free deduplication receipts.",
        )
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        days = options["days"]
        batch_size = options["batch_size"]
        receipt_days = options["receipt_days"]
        if days < 1 or batch_size < 1 or receipt_days <= days:
            raise CommandError(
                "Receipt retention must exceed payload retention; batch-size positive."
            )

        cutoff = timezone.now() - timedelta(days=days)
        eligible = IncomingMessage.objects.filter(
            created_at__lt=cutoff, deliveries__isnull=True
        ).order_by("created_at")
        receipt_cutoff = timezone.now() - timedelta(days=receipt_days)
        old_receipts = IncomingReceipt.objects.filter(
            created_at__lt=receipt_cutoff
        ).exclude(original_message_id__in=IncomingMessage.objects.values("id"))
        if options["dry_run"]:
            self.stdout.write(
                f"Would delete {eligible.count()} expired inbound payload(s), "
                f"{old_receipts.count()} expired replay receipt(s)."
            )
            return

        count = 0
        while True:
            ids = list(eligible.values_list("pk", flat=True)[:batch_size])
            if not ids:
                break
            deleted, details = IncomingMessage.objects.filter(pk__in=ids).delete()
            count += details.get("ingress.IncomingMessage", 0)
        cleared_receipts = 0
        while True:
            ids = list(old_receipts.values_list("id", flat=True)[:batch_size])
            if not ids:
                break
            _, details = IncomingReceipt.objects.filter(pk__in=ids).delete()
            cleared_receipts += details.get("ingress.IncomingReceipt", 0)
        self.stdout.write(
            self.style.SUCCESS(
                f"Deleted {count} expired inbound payload(s) and "
                f"{cleared_receipts} replay receipt(s)."
            )
        )
