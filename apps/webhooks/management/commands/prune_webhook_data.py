from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import (
    Case,
    DateTimeField,
    DurationField,
    Exists,
    ExpressionWrapper,
    F,
    IntegerField,
    OuterRef,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Cast, Coalesce
from django.utils import timezone

from apps.billing.workspace_entitlements import active_paid_subscriptions, lock_workspace
from apps.webhooks.acceptance_receipts import archive_receipts
from apps.webhooks.models import AcceptanceReceipt, DeliveryAttempt, Event


def expired_events(now, days):
    latest_attempt = DeliveryAttempt.objects.filter(event_id=OuterRef("pk")).order_by(
        "-attempt_number",
    ).values("created_at")[:1]
    terminal = Event.objects.filter(
        status__in=[Event.Status.DELIVERED, Event.Status.FAILED],
        delivery_lease_id__isnull=True,
    ).annotate(
        completed=Coalesce("delivered_at", Subquery(latest_attempt), "created_at"),
    )
    if days is not None:
        return terminal.filter(completed__lt=now - timedelta(days=days))
    paid = active_paid_subscriptions(OuterRef("endpoint__project__account_id"), now=now)
    from apps.billing.models import WorkspaceEnterpriseContract

    contracts = WorkspaceEnterpriseContract.objects.filter(
        workspace_id=OuterRef("endpoint__project__account_id"), workspace__is_active=True,
        status="approved", approved_at__lte=now, valid_from__lte=now, valid_until__gt=now,
        retention_days__isnull=False,
    )
    return terminal.annotate(
        contract_days=Subquery(contracts.values("retention_days")[:1]),
    ).filter(
        completed__lt=Case(
            When(contract_days__isnull=False,
                 then=Value(now) - ExpressionWrapper(
                     Cast(F("contract_days"), IntegerField()) * Value(timedelta(days=1)),
                     output_field=DurationField(),
                 )),
            When(Exists(paid.filter(plan_code="team")),
                 then=Value(now - timedelta(days=settings.WEBHOOK_TEAM_LOG_RETENTION_DAYS))),
            When(Exists(paid.filter(plan_code="flex")),
                 then=Value(now - timedelta(days=settings.WEBHOOK_EVENT_RETENTION_DAYS))),
            default=Value(now - timedelta(days=settings.WEBHOOK_FREE_LOG_RETENTION_DAYS)),
            output_field=DateTimeField(),
        ),
        # Pre-filter with the indexed created timestamp before checking attempts.
        created_at__lt=now - timedelta(days=min(7,
            settings.WEBHOOK_FREE_LOG_RETENTION_DAYS,
            settings.WEBHOOK_EVENT_RETENTION_DAYS,
            settings.WEBHOOK_TEAM_LOG_RETENTION_DAYS,
        )),
    )


class Command(BaseCommand):
    help = "Expire terminal webhook logs by workspace plan and retain compact receipts."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, help="Override the plan window for a repair run.")
        parser.add_argument("--batch-size", type=int, default=250)
        parser.add_argument("--batches", type=int, default=40)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        days, batch_size, batches = (options.get(key) for key in ("days", "batch_size", "batches"))
        if (days is not None and days < 1) or batch_size < 1 or batches < 1:
            raise CommandError("Days, batch size, and batch count must be positive.")
        now = timezone.now()
        due = expired_events(now, days)
        if options["dry_run"]:
            self.stdout.write(f"Would delete {due.count()} terminal event(s).")
            return

        deleted_events = 0
        for _ in range(batches):
            account_id = due.order_by("created_at").values_list(
                "endpoint__project__account_id", flat=True,
            ).first()
            if account_id is None:
                break
            with transaction.atomic():
                lock_workspace(account_id)
                expired = list(
                    due.filter(endpoint__project__account_id=account_id)
                    .select_for_update(of=("self",)).select_related("endpoint")
                    .order_by("created_at")[:batch_size]
                )
                per_project = {}
                for event in expired:
                    per_project.setdefault(event.endpoint.project_id, []).append(event)
                for project_id, events in per_project.items():
                    archive_receipts(project_id, events, now)
                _, details = Event.objects.filter(pk__in=[event.pk for event in expired]).delete()
                deleted_events += details.get("webhooks.Event", 0)

        for _ in range(batches):
            receipts = list(AcceptanceReceipt.objects.filter(expires_at__lte=now)
                            .order_by("expires_at").values_list("pk", flat=True)[:batch_size])
            if not receipts:
                break
            AcceptanceReceipt.objects.filter(pk__in=receipts, expires_at__lte=now).delete()
        self.stdout.write(self.style.SUCCESS(f"Deleted {deleted_events} terminal event(s)."))
