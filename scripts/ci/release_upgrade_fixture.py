"""Synthetic main-schema upgrade and pre-upgrade backup restoration assertions."""

import os
from datetime import date, timedelta
from urllib.parse import urlsplit

import django


def main():
    url = urlsplit(os.environ["DATABASE_URL"])
    if (
        os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
        or url.hostname != "127.0.0.1"
        or url.username != "ci"
        or url.path not in {"/hookstride_upgrade", "/hookstride_restore"}
    ):
        raise SystemExit("Refusing to access any non-fixture database.")
    mode = os.environ["HOOKSTRIDE_UPGRADE_MODE"]
    assert mode in {"seed", "upgraded", "restored"}
    assert (url.path == "/hookstride_restore") == (mode == "restored")
    django.setup()

    from django.db import connection, transaction
    from django.db.migrations.recorder import MigrationRecorder
    from django.utils import timezone

    from apps.alerts.models import FailureAlertRateWindow
    from apps.billing.purchase_terms import snapshot_purchase_terms
    from apps.controlplane.models import BillingRecord, BillingRefund, ProjectSubscription
    from apps.ingress.models import EventRoute, IncomingSource
    from apps.ingress.route_conditions import condition_signature
    from apps.webhooks.models import Account, Endpoint, Event, Project, UsageMonthly

    assert connection.vendor == "postgresql"
    flex_terms = snapshot_purchase_terms({
        "billing_kind": "credits", "amount_minor": 3000, "currency": "GHS",
        "monthly_event_quota": None, "credits_per_purchase": 10_000,
    })
    team_terms = snapshot_purchase_terms({
        "billing_kind": "period", "amount_minor": 19900, "currency": "GHS",
        "monthly_event_quota": 100_000,
    })
    # The current main may already have performed the verification-state
    # migration. Do not pretend a new Ops-only upgrade runs it a second time.
    # The fixture IDs carry the seed schema generation through the backup and
    # restore without weakening the assertion that every record is preserved.
    verification_schema = MigrationRecorder(connection).migration_qs.filter(
        app="controlplane", name="0009_billingrecord_verification_state",
    ).exists()
    seeded_current = (
        verification_schema if mode == "seed"
        else BillingRecord.objects.filter(external_id="legacy-team-verified-pending").exists()
    )
    expected = {
        "legacy-flex-paid": ("flex", "succeeded", 3000, 10_000, flex_terms, ""),
        "legacy-flex-refunded": ("flex", "refunded", 3000, 10_000, flex_terms, ""),
    }
    if seeded_current:
        expected.update({
            "legacy-team-verified-pending": ("team", "pending", 19900, None, team_terms, "pending"),
            "legacy-team-unverified-unsnapshotted": ("team", "unverified", 19900, None, None, ""),
        })
    else:
        expected.update({
            "legacy-team-pending": ("team", "pending", 19900, None, team_terms, ""),
            "legacy-team-unsnapshotted": ("team", "pending", 19900, None, None, ""),
        })
    with transaction.atomic():
        if mode == "seed":
            assert not Account.objects.exists()
            for code, quota, metadata in (
                ("flex", None, {"flex_credits": 9000}),
                ("team", 100_000, {}),
            ):
                account = Account.objects.create(name=f"Fixture {code}", slug=f"fixture-{code}")
                project = Project.objects.create(
                    account=account, name="Historical", slug="historical",
                    monthly_event_quota=quota,
                )
                FailureAlertRateWindow.objects.create(
                    project=project,
                    window_start=timezone.now().replace(minute=0, second=0, microsecond=0),
                    reserved_count=3, test_email_count=2,
                )
                sub = ProjectSubscription.objects.create(
                    project=project, provider="direct", plan_code=code, metadata=metadata,
                    current_period_end=(
                        timezone.now() + timedelta(days=15) if code == "team" else None
                    ),
                )
                for ref, values in expected.items():
                    plan, status, amount, granted, terms, provider_status = values
                    if plan != code:
                        continue
                    verification_fields = (
                        {"provider_status": provider_status} if verification_schema else {}
                    )
                    record = BillingRecord.objects.create(
                        subscription=sub, provider="direct", external_id=ref,
                        plan_code=plan, status=status, amount_minor=amount, currency="GHS",
                        occurred_at=timezone.now(), credits_granted=granted, purchase_terms=terms,
                        **verification_fields,
                    )
                    if status == "refunded":
                        BillingRefund.objects.create(
                            billing_record=record, provider_refund_id="fixture-refund",
                            status="processed", amount_minor=amount, currency="GHS",
                            reconciled=True, entitlement_adjusted=True,
                        )
                endpoint = Endpoint.objects.create(
                    project=project, name="Receiver", url="https://example.invalid/hook",
                    signing_secret="fixture-only-signing-material",
                )
                source = IncomingSource(
                    project=project, name="Historical source", provider="custom",
                    routing="rules", signing_secret="fixture-only-opaque-source-secret",
                )
                IncomingSource.objects.bulk_create([source])
                conditions = {"mode": "all", "rules": [{"path": "id", "op": "exists"}]}
                EventRoute.objects.bulk_create([EventRoute(
                    source=source, endpoint=endpoint, event_pattern="",
                    condition_pattern="fixture.*", conditions=conditions,
                    condition_signature=condition_signature(conditions),
                )])
                Event.objects.create(
                    endpoint=endpoint, event_type="fixture.retained", payload={"sequence": 1},
                    status="delivered", idempotency_key="fixture-idempotency",
                )
                UsageMonthly.objects.create(
                    project=project, period_start=date(2026, 11, 1),
                    events_ingested=1000, events_delivered=1000, delivery_attempts=1001,
                )

        assert Account.objects.count() == Project.objects.count() == 2
        assert FailureAlertRateWindow.objects.count() == 2
        for window in FailureAlertRateWindow.objects.all():
            assert (window.reserved_count, window.test_email_count) == (3, 2)
        assert BillingRecord.objects.count() == len(expected)
        for ref, (plan, status, amount, granted, terms, provider_status) in expected.items():
            record = BillingRecord.objects.get(external_id=ref)
            if (
                mode == "upgraded" and verification_schema
                and not seeded_current and status == "pending"
            ):
                status = "unverified"
            if verification_schema:
                assert record.provider_status == provider_status
            assert (record.plan_code, record.status, record.amount_minor) == (plan, status, amount)
            assert record.currency == "GHS"
            assert record.credits_granted == granted
            assert record.purchase_terms == terms
            if mode == "upgraded":
                assert record.team_allowance_window == "calendar_month"
                assert record.reserved_plan is None
        refund = BillingRefund.objects.get(provider_refund_id="fixture-refund")
        assert refund.reconciled and refund.entitlement_adjusted
        assert refund.billing_record.status == "refunded"
        flex = ProjectSubscription.objects.get(plan_code="flex")
        team = ProjectSubscription.objects.get(plan_code="team")
        assert flex.metadata["flex_credits"] == 9000
        assert team.project.monthly_event_quota == 100_000
        assert team.current_period_end is not None
        assert UsageMonthly.objects.count() == Event.objects.count() == 2
        assert Endpoint.objects.count() == 2
        assert IncomingSource.objects.count() == EventRoute.objects.count() == 2
        for route in EventRoute.objects.all():
            assert route.event_pattern == route.match_path == route.match_value == ""
            assert route.condition_pattern == "fixture.*"
            assert route.conditions == {"mode": "all", "rules": [{"path": "id", "op": "exists"}]}
            assert route.condition_signature == condition_signature(route.conditions)
        for usage in UsageMonthly.objects.all():
            assert (usage.events_ingested, usage.events_delivered, usage.delivery_attempts) == (
                1000, 1000, 1001,
            )
        for event in Event.objects.select_related("endpoint"):
            assert event.status == "delivered" and event.payload == {"sequence": 1}
            assert event.idempotency_key == "fixture-idempotency"
            assert event.endpoint.signing_secret == "fixture-only-signing-material"
    print(f"Verified synthetic {mode} fixture: charges, refund, quotas, usage and signed events.")


if __name__ == "__main__":
    main()
