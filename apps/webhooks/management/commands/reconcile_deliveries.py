import json
from collections import Counter
from datetime import timedelta
from uuid import UUID

from django.core.management.base import BaseCommand
from django.db.models import Exists, OuterRef, Subquery
from django.utils import timezone

from apps.webhooks.delivery_failure import classify_failure
from apps.webhooks.delivery_recovery import recover_delivery_queue
from apps.webhooks.delivery_state import due_pending, interrupted
from apps.webhooks.metrics import _queue_snapshot
from apps.webhooks.models import DeliveryAttempt, Event, Project


class Command(BaseCommand):
    help = "Inspect a project's queue and terminal failures. Read-only unless --publish-due."

    def add_arguments(self, parser):
        parser.add_argument("--project", required=True, type=UUID)
        parser.add_argument("--hours", type=int, default=24, choices=range(1, 169), metavar="1–168")
        parser.add_argument("--limit", type=int, default=50, choices=range(1, 501), metavar="1–500")
        parser.add_argument("--publish-due", action="store_true")

    def handle(self, *args, **options):
        project_id = options["project"]
        now = timezone.now()
        since = now - timedelta(hours=options["hours"])
        limit = options["limit"]
        events = Event.objects.filter(endpoint__project_id=project_id)
        attempts = DeliveryAttempt.objects.filter(event_id=OuterRef("pk")).order_by(
            "-attempt_number"
        )
        acknowledged = attempts.filter(status_code__gte=200, status_code__lt=300)
        failures = (
            events.filter(status=Event.Status.FAILED, created_at__range=(since, now))
            .annotate(
                latest_code=Subquery(attempts.values("status_code")[:1]),
                acknowledged=Exists(acknowledged),
            )
            .order_by("-created_at", "id")
        )
        classified = [
            {
                "id": str(event.id),
                "attempt_count": event.attempt_count,
                "http_status": event.latest_code,
                "classification": classify_failure(
                    code=event.latest_code,
                    error=event.last_error,
                    acknowledged=event.acknowledged or event.delivered_at is not None,
                ),
            }
            for event in failures.only("id", "attempt_count", "last_error", "delivered_at")[:limit]
        ]
        report = {
            "project": str(project_id),
            "window_start": since.isoformat(),
            "as_of": now.isoformat(),
            "queue": _queue_snapshot(project=Project(pk=project_id), now=now),
            "failed_total": failures.count(),
            "reported_failures_by_class": dict(
                Counter(row["classification"] for row in classified)
            ),
            "failed_sample": classified,
            "interrupted_sample": self._queue_sample(events.filter(interrupted(now)), limit),
            "due_sample": self._queue_sample(events.filter(due_pending(now)), limit),
        }
        if options["publish_due"]:
            report["wakeups_published"] = recover_delivery_queue(
                project_id=project_id,
                limit=limit,
            )
        self.stdout.write(json.dumps(report))

    @staticmethod
    def _queue_sample(events, limit):
        return [
            {"id": str(event_id), "attempt_count": attempts}
            for event_id, attempts in events.order_by("created_at", "id").values_list(
                "id", "attempt_count"
            )[:limit]
        ]
