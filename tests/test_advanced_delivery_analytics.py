import base64
from copy import deepcopy
from datetime import timedelta
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.models import WorkspaceEnterpriseContract
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription
from apps.ingress.models import IncomingDelivery, IncomingMessage, IncomingSource
from apps.webhooks.models import Account, DeliveryAttempt, Endpoint, Event, Project


def expected_histogram(counts):
    bounds = (0, 10, 25, 50, 100, 250, 500, 1000, 5000, 30000, None)
    return [
        {"lower_ms": lower, "upper_ms": upper, "count": count}
        for lower, upper, count in zip(bounds[:-1], bounds[1:], counts, strict=True)
    ]


@override_settings(
    HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=False,
    WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.urlsafe_b64encode(b"x" * 32).decode(),
)
class AdvancedAnalyticsTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="analytics@example.test")
        self.account = Account.objects.create(name="Analytics", slug="analytics")
        AccountMembership.objects.create(
            account=self.account, user=user, role=AccountMembership.Role.VIEWER
        )
        self.project = Project.objects.create(
            account=self.account, name="Analytics", slug="analytics"
        )
        peer = Account.objects.create(name="Peer", slug="analytics-peer")
        self.peer = Project.objects.create(account=peer, name="Peer", slug="peer")
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://example.test/secret"
        )
        now = timezone.now()
        _, token = ControlToken.issue(
            user=user, name="Dashboard session", expires_at=now + timedelta(hours=1)
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.now = now

    def path(self, project=None):
        return f"/control/v2/projects/{(project or self.project).pk}/advanced-analytics/"

    def team(self):
        return ProjectSubscription.objects.create(
            project=self.project,
            provider=ProjectSubscription.Provider.DIRECT,
            status=ProjectSubscription.Status.ACTIVE,
            plan_code="team",
            current_period_end=self.now + timedelta(days=1),
        )

    def event(self, age, status, duration=0, endpoint=None):
        e = Event.objects.create(
            endpoint=endpoint or self.endpoint,
            event_type="fixture",
            status=status,
            payload={"private": "must-not-leak"},
        )
        created = self.now - timedelta(hours=age)
        Event.objects.filter(pk=e.pk).update(
            created_at=created,
            delivered_at=created + timedelta(milliseconds=duration)
            if status == "delivered"
            else None,
        )
        return e, created

    def attempt(self, e, created, num, code, duration, response):
        a = DeliveryAttempt.objects.create(
            event=e,
            attempt_number=num,
            status_code=code,
            duration_ms=duration,
            receiver_response_ms=response,
            response_body="private-body",
        )
        DeliveryAttempt.objects.filter(pk=a.pk).update(
            created_at=created + timedelta(milliseconds=duration or 1)
        )

    def test_plan_and_tenant_gate_even_with_old_flag_disabled(self):
        self.assertEqual(self.client.get(self.path()).status_code, 403)
        self.assertEqual(self.client.get(self.path(self.peer)).status_code, 404)
        self.assertEqual(self.client.get(self.path().replace("/v2/", "/v1/")).status_code, 404)
        sub = self.team()
        for suffix in ("?window=2h", "?window=1h&window=24h", "?other=1"):
            self.assertEqual(self.client.get(self.path() + suffix).status_code, 400)
        sub.current_period_end = self.now - timedelta(seconds=1)
        sub.save(update_fields=["current_period_end"])
        self.assertEqual(self.client.get(self.path()).status_code, 403)

    def test_approved_custom_contract_is_validated(self):
        contract = WorkspaceEnterpriseContract.objects.create(
            workspace=self.account,
            reference="synthetic-contract",
            valid_from=self.now - timedelta(days=1),
            valid_until=self.now + timedelta(days=1),
        )
        with patch("apps.events.advanced_analytics.local_snapshot") as query:
            query.side_effect = ValueError("fixture authorization reached")
            with self.assertRaises(ValueError):
                self.client.get(self.path())
        contract.status = WorkspaceEnterpriseContract.Status.REVOKED
        contract.save(update_fields=["status"])
        self.assertEqual(self.client.get(self.path()).status_code, 403)

    @skipUnless(connection.vendor == "postgresql", "real PostgreSQL percentile query")
    def test_real_percentiles_sources_periods_and_empty_samples(self):
        self.team()
        own_source = IncomingSource.objects.create(
            project=self.project,
            name="Own",
            provider="custom",
            signing_secret="test-only",
        )
        foreign_source = IncomingSource.objects.create(
            project=self.peer,
            name="Foreign",
            provider="custom",
            signing_secret="test-only",
        )
        for age, duration in [(2, 20), (3, 100), (4, 900)]:
            e, created = self.event(age, "delivered", duration)
            self.attempt(e, created, 1, 200, duration, duration)
            source = own_source if duration != 900 else foreign_source
            message = IncomingMessage.objects.create(
                source=source,
                external_id=str(duration),
                event_type="fixture",
                payload={},
                content_hash="a" * 64,
            )
            IncomingDelivery.objects.create(message=message, event=e)
        failed, created = self.event(1, "failed")
        self.attempt(failed, created, 1, 503, 50, None)
        self.attempt(failed, created, 2, None, 60, None)
        self.event(30, "pending")
        other = Endpoint.objects.create(
            project=self.peer, name="Other", url="https://other.test/private"
        )
        self.event(2, "delivered", 99000, endpoint=other)
        result = self.client.get(self.path() + "?window=24h")
        self.assertEqual(result.status_code, 200, result.data)
        data = result.data
        self.assertEqual(
            data["current"]["events"],
            {
                "accepted": 4,
                "delivered": 3,
                "failed": 1,
                "pending": 0,
                "recovered_after_retry": 0,
            },
        )
        self.assertEqual(
            data["current"]["latency"]["end_to_end_ms"],
            {
                "samples": 3,
                "p50": 100,
                "p95": 900,
                "p99": 900,
                "histogram": expected_histogram([0, 1, 0, 0, 1, 0, 1, 0, 0, 0]),
            },
        )
        self.assertEqual(
            data["current"]["attempts"], {"total": 5, "retried": 1, "with_http_status": 4}
        )
        self.assertEqual(data["previous"]["events"]["pending"], 1)
        self.assertEqual(
            data["previous"]["latency"]["receiver_ms"],
            {
                "samples": 0, "p50": None, "p95": None, "p99": None,
                "histogram": expected_histogram([0] * 10),
            },
        )
        self.assertEqual(data["coverage"]["source_unattributed_events"], 2)
        self.assertEqual(len(data["sources"]), 1)
        self.assertEqual(data["sources"][0]["id"], str(own_source.pk))
        self.assertNotIn(str(foreign_source.pk), str(data))
        self.assertEqual(data["destinations"][0]["id"], str(self.endpoint.pk))
        self.assertNotIn("must-not-leak", str(data))
        self.assertNotIn("private-body", str(data))
        self.assertNotIn(str(other.pk), str(data))

    @skipUnless(connection.vendor == "postgresql", "real PostgreSQL histogram query")
    def test_exact_histogram_boundaries_and_legacy_receipt_compatibility(self):
        from apps.events.advanced_analytics import validate_snapshot
        from apps.events.go_history import GoHistoryUnavailable

        self.team()
        values = (0, 9, 10, 24, 25, 49, 50, 99, 100, 249, 250, 499,
                  500, 999, 1000, 4999, 5000, 29999, 30000, 60000)
        for index, duration in enumerate(values):
            event, created = self.event(2, "delivered", duration)
            self.attempt(event, created, 1, 200, duration, duration if index % 2 == 0 else None)
        event, created = self.event(30, "delivered", 30000)
        self.attempt(event, created, 1, 200, 30000, None)
        result = self.client.get(self.path() + "?window=24h")
        self.assertEqual(result.status_code, 200, result.data)
        data = result.data
        for metrics in (data["current"], data["destinations"][0]):
            latency = metrics["latency"]
            for stage in ("end_to_end_ms", "dispatch_ms"):
                self.assertEqual(latency[stage]["samples"], 20)
                self.assertEqual(latency[stage]["histogram"], expected_histogram([2] * 10))
            self.assertEqual(latency["receiver_ms"]["samples"], 10)
            self.assertEqual(latency["receiver_ms"]["histogram"], expected_histogram([1] * 10))
        previous = data["previous"]["latency"]
        self.assertEqual(previous["dispatch_ms"]["histogram"], expected_histogram([0] * 9 + [1]))
        self.assertEqual(previous["receiver_ms"]["histogram"], expected_histogram([0] * 10))

        # Django accepts earlier exact Go receipts without bins during a phased
        # rollout, but refuses malformed or inconsistent asserted histograms.
        old = deepcopy(data)
        for metrics in (old["current"], old["previous"], *old["destinations"], *old["sources"]):
            for distribution in metrics["latency"].values():
                distribution.pop("histogram")
        self.assertEqual(validate_snapshot(old, self.project, "24h"), old)
        def move_all_to_first(histogram):
            histogram[0]["count"] = 20
            for row in histogram[1:]:
                row["count"] = 0

        for mutate in (
            lambda h: h[0].update(count=True),
            lambda h: h[0].update(upper_ms=11),
            lambda h: h[0].update(count=3),
            move_all_to_first,
        ):
            bad = deepcopy(data)
            mutate(bad["current"]["latency"]["dispatch_ms"]["histogram"])
            with self.assertRaises(GoHistoryUnavailable):
                validate_snapshot(bad, self.project, "24h")

    @skipUnless(connection.vendor == "postgresql", "real PostgreSQL ranked histogram groups")
    def test_histogram_resource_limit_preserves_exact_totals_and_rank(self):
        self.team()
        endpoints = [
            Endpoint.objects.create(
                project=self.project, name=f"Receiver {index}",
                url=f"https://example.test/receiver-{index}",
            )
            for index in range(101)
        ]
        for endpoint in endpoints:
            self.event(2, "pending", endpoint=endpoint)
        self.event(2, "pending", endpoint=endpoints[-1])
        response = self.client.get(self.path() + "?window=24h")
        self.assertEqual(response.status_code, 200, response.data)
        data = response.data
        self.assertEqual(data["coverage"]["destination_groups"], 101)
        self.assertEqual(data["current"]["events"]["accepted"], 102)
        expected = [str(endpoints[-1].pk)] + sorted(str(row.pk) for row in endpoints[:-1])[:99]
        self.assertEqual([row["id"] for row in data["destinations"]], expected)
        self.assertEqual(data["destinations"][0]["events"]["accepted"], 2)
        for row in data["destinations"]:
            self.assertEqual(
                row["latency"]["end_to_end_ms"]["histogram"], expected_histogram([0] * 10),
            )

    def test_go_drift_refuses_wrong_scope(self):
        self.team()
        with (
            patch("apps.events.go_history.uses_go_history", return_value=True),
            patch(
                "apps.events.go_history.advanced_analytics",
                return_value={"project": str(self.peer.pk)},
            ),
        ):
            self.assertEqual(self.client.get(self.path()).status_code, 503)

    @skipUnless(connection.vendor == "postgresql", "real PostgreSQL response and fresh auth")
    def test_slow_snapshot_rechecks_token_user_and_authority(self):
        from uuid import uuid4

        from apps.events.advanced_analytics import local_snapshot

        self.team()
        token = ControlToken.objects.get(user__username="analytics@example.test")
        user = token.user
        cases = (
            (
                lambda: ControlToken.objects.filter(pk=token.pk).update(revoked_at=timezone.now()),
                lambda: ControlToken.objects.filter(pk=token.pk).update(revoked_at=None),
                401,
            ),
            (
                lambda: ControlToken.objects.filter(pk=token.pk).update(
                    expires_at=self.now - timedelta(seconds=1)
                ),
                lambda: ControlToken.objects.filter(pk=token.pk).update(
                    expires_at=self.now + timedelta(hours=1)
                ),
                401,
            ),
            (
                lambda: get_user_model().objects.filter(pk=user.pk).update(is_active=False),
                lambda: get_user_model().objects.filter(pk=user.pk).update(is_active=True),
                401,
            ),
            (
                lambda: Project.objects.filter(pk=self.project.pk).update(
                    django_admission_epoch=uuid4()
                ),
                lambda: None,  # Epoch is immutable; TestCase rolls back the fixture.
                503,
            ),
        )
        for mutate, restore, code in cases:

            def read(*args, mutate=mutate):
                result = local_snapshot(*args)
                mutate()
                return result

            try:
                with patch("apps.events.advanced_analytics.local_snapshot", side_effect=read):
                    result = self.client.get(self.path())
                self.assertEqual(result.status_code, code, result.data)
                self.assertNotIn("current", result.data)
            finally:
                restore()

    @skipUnless(connection.vendor == "postgresql", "real PostgreSQL response size")
    def test_local_snapshot_over_budget_fails_closed(self):
        self.team()
        with patch("apps.events.go_history.ANALYTICS_MAX_RESPONSE_BYTES", 16):
            result = self.client.get(self.path())
        self.assertEqual(result.status_code, 503)
        self.assertNotIn("current", result.data)
