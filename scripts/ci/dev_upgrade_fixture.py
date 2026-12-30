"""Verify a real backend-dev migration history using only synthetic fixture rows."""

import os
from datetime import date
from urllib.parse import urlsplit
from uuid import uuid4

import django


def main():
    url = urlsplit(os.environ["DATABASE_URL"])
    mode = os.environ["HOOKSTRIDE_UPGRADE_MODE"]
    if (
        os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
        or url.hostname != "127.0.0.1"
        or url.username != "ci"
        or url.path not in {"/hookstride_upgrade", "/hookstride_restore"}
        or mode not in {"seed", "upgraded", "restored"}
        or (url.path == "/hookstride_restore") != (mode == "restored")
    ):
        raise SystemExit("Refusing any non-fixture database.")
    django.setup()

    from django.apps import apps
    from django.db import connection, transaction
    from django.utils import timezone

    from apps.alerts.models import FailureAlertRateWindow
    from apps.controlplane.models import BillingRecord, ProjectSubscription
    from apps.ingress.models import EventRoute, IncomingSource
    from apps.ingress.route_conditions import condition_signature
    from apps.webhooks.models import (
        Account,
        DeliveryAttempt,
        Endpoint,
        Event,
        Project,
        UsageMonthly,
    )

    assert connection.vendor == "postgresql"
    conditions = {"mode": "all", "rules": [{"path": "test", "op": "eq", "value": True}]}
    terms = {
        "amount_minor": 3000, "currency": "GHS", "billing_kind": "credits",
        "monthly_event_quota": None, "credits_per_purchase": 25_000,
    }
    with transaction.atomic():
        if mode == "seed":
            assert not Account.objects.exists()
            account = Account.objects.create(name="Dev fixture", slug="dev-upgrade")
            project = Project.objects.create(
                account=account, name="Fixture", slug="fixture", monthly_event_quota=1000,
            )
            sub = ProjectSubscription.objects.create(
                project=project, provider="direct", plan_code="flex",
                metadata={"flex_credits": 1234},
            )
            BillingRecord.objects.create(
                subscription=sub, provider="direct", external_id="dev-purchase",
                plan_code="flex", amount_minor=3000, currency="GHS",
                status="succeeded", occurred_at=timezone.now(), reserved_plan=terms,
            )
            endpoint = Endpoint.objects.create(
                project=project, name="Fixture", url="https://example.invalid/hook",
                signing_secret="fixture-only-signing-material",
            )
            event = Event.objects.create(
                endpoint=endpoint, event_type="fixture.delivery", payload={"test": True},
                status="delivered",
            )
            DeliveryAttempt.objects.create(
                event=event, attempt_number=1, internal_pre_dispatch_ms=17,
                receiver_response_ms=29,
            )
            UsageMonthly.objects.create(
                project=project, period_start=date(2026, 11, 1), events_ingested=17,
            )
            FailureAlertRateWindow.objects.create(
                project=project, window_start=timezone.now(), test_email_count=2,
            )
            source = IncomingSource.objects.create(
                project=project, name="Fixture", provider="custom",
                signing_secret="fixture-inbound-secret", go_managed=True,
            )
            EventRoute.objects.bulk_create([EventRoute(
                source=source, endpoint=endpoint, event_pattern="fixture.*",
                conditions=conditions, condition_signature=condition_signature(conditions),
            )])
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO controlplane_retired_consumer_identity "
                    "(id, provider, external_id, project_id, metadata, last_seen_at, created_at) "
                    "VALUES (%s, 'rapidapi', 'fixture-retired', %s, '{}', now(), now())",
                    [uuid4(), project.pk],
                )

        sub = ProjectSubscription.objects.get(project__account__slug="dev-upgrade")
        assert sub.metadata["flex_credits"] == 1234
        record = BillingRecord.objects.get(external_id="dev-purchase")
        assert record.status == "succeeded" and record.reserved_plan == terms
        if mode == "upgraded":
            assert record.purchase_terms is None
            active = apps.get_model("controlplane", "ExternalConsumerIdentity")
            assert not active.objects.exists(), "Retired identities must not be re-enrolled."
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM controlplane_retired_consumer_identity "
                "WHERE external_id='fixture-retired'"
            )
            assert cursor.fetchone()[0] == 1
        route = EventRoute.objects.get(source__project=sub.project)
        assert route.conditions == conditions
        assert route.condition_signature == condition_signature(conditions)
        if mode == "upgraded":
            assert route.event_pattern == "" and route.condition_pattern == "fixture.*"
        else:
            assert route.event_pattern == "fixture.*"
        attempt = DeliveryAttempt.objects.get(event__endpoint__project=sub.project)
        assert (attempt.internal_pre_dispatch_ms, attempt.receiver_response_ms) == (17, 29)
        assert UsageMonthly.objects.get(project=sub.project).events_ingested == 17
        assert FailureAlertRateWindow.objects.get(project=sub.project).test_email_count == 2
        endpoint = Endpoint.objects.get(project=sub.project)
        assert endpoint.signing_secret == "fixture-only-signing-material"
    print(f"Verified dev {mode}: old migration history, retained identities, routes and billing.")


if __name__ == "__main__":
    main()
