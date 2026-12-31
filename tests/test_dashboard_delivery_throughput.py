from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken
from apps.webhooks.models import Account, Endpoint, Event, Project


@override_settings(HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=False)
class DashboardDeliveryThroughputTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username="throughput@example.test",
            email="throughput@example.test",
        )
        account = Account.objects.create(name="Traffic", slug="traffic")
        AccountMembership.objects.create(
            account=account,
            user=user,
            role=AccountMembership.Role.VIEWER,
        )
        self.project = Project.objects.create(account=account, name="Traffic", slug="traffic")
        other = Account.objects.create(name="Other", slug="traffic-other")
        self.other = Project.objects.create(account=other, name="Other", slug="other")
        self.endpoint = Endpoint.objects.create(
            project=self.project,
            name="Active",
            url="https://example.com",
        )
        paused = Endpoint.objects.create(
            project=self.project,
            name="Paused",
            url="https://example.com",
            is_active=False,
        )
        foreign = Endpoint.objects.create(
            project=self.other,
            name="Other",
            url="https://example.com",
        )
        self.now = timezone.now()
        for endpoint, state, attempts, age in [
            (self.endpoint, Event.Status.DELIVERED, 2, 10),
            (self.endpoint, Event.Status.PENDING, 1, 10),
            (self.endpoint, Event.Status.PENDING, 0, 10),
            (self.endpoint, Event.Status.FAILED, 1, 10),
            (self.endpoint, Event.Status.DELIVERED, 1, 120),
            (self.endpoint, Event.Status.FAILED, 2, 2 * 1440),
            (self.endpoint, Event.Status.DELIVERED, 1, 15 * 1440),
            (paused, Event.Status.DELIVERED, 1, 10),
            (foreign, Event.Status.FAILED, 1, 10),
        ]:
            event = Event.objects.create(
                endpoint=endpoint,
                status=state,
                attempt_count=attempts,
                event_type="test",
                payload={},
            )
            Event.objects.filter(pk=event.pk).update(created_at=self.now - timedelta(minutes=age))
        _, token = ControlToken.issue(
            user=user,
            name="Dashboard session",
            expires_at=self.now + timedelta(hours=1),
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    def path(self, project):
        return f"/control/v2/projects/{project.pk}/delivery-throughput/"

    @patch("apps.billing.workspace_entitlements.effective_resource_plan", return_value="flex")
    def test_windows_match_dashboard_and_exclude_new_pending_paused_and_foreign(self, _plan):
        for window, size, counts in [
            ("1h", 6, (1, 1, 1)),
            ("24h", 6, (2, 1, 1)),
            ("7d", 7, (2, 1, 2)),
            ("30d", 6, (3, 1, 2)),
        ]:
            with self.subTest(window=window):
                response = self.client.get(self.path(self.project), {"window": window})
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data["window"], window)
                buckets = response.data["buckets"]
                self.assertEqual(len(buckets), size)
                self.assertEqual(
                    tuple(
                        sum(b[key] for b in buckets) for key in ("delivered", "retried", "failed")
                    ),
                    counts,
                )
        self.assertEqual(self.client.get(self.path(self.other)).status_code, 404)

    def test_invalid_and_duplicate_windows(self):
        for suffix in ("?window=2h", "?window=1h&window=24h", "?other=1"):
            self.assertEqual(self.client.get(self.path(self.project) + suffix).status_code, 400)

    def test_go_snapshot_must_match_requested_project_and_window(self):
        with (
            patch("apps.events.go_history.uses_go_history", return_value=True),
            patch("apps.events.go_history._read_v3", return_value={"project": str(self.other.pk)}),
        ):
            self.assertEqual(self.client.get(self.path(self.project)).status_code, 503)

    @override_settings(HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=True)
    def test_long_window_keeps_existing_plan_gate(self):
        response = self.client.get(self.path(self.project), {"window": "30d"})
        self.assertEqual(response.status_code, 403)

    @override_settings(HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=True)
    def test_retention_is_independent_of_advanced_reports(self):
        from apps.billing.models import WorkspaceEnterpriseContract

        path = self.path(self.project)
        for plan, days in (("flex", 30), ("team", 90)):
            with patch(
                "apps.billing.workspace_entitlements.effective_resource_plan", return_value=plan
            ):
                self.assertEqual(self.client.get(path, {"window": f"{days}d"}).status_code, 200)
                self.assertEqual(self.client.get(path, {"window": f"{days + 1}d"}).status_code, 403)
        now = timezone.now()
        WorkspaceEnterpriseContract.objects.create(
            workspace=self.project.account,
            reference="custom-history",
            valid_from=now,
            valid_until=now + timedelta(days=30),
        )
        # Main contracts have no retention field. A contract alone cannot authorize extra history.
        self.assertEqual(self.client.get(path, {"window": "135d"}).status_code, 403)
        with patch(
            "apps.billing.workspace_entitlements.effective_resource_plan",
            side_effect=["team", "free"],
        ):
            self.assertEqual(self.client.get(path, {"window": "30d"}).status_code, 403)

    def test_revoked_bearer_during_read_withholds_results(self):
        def revoke(*args):
            ControlToken.objects.filter(name="Dashboard session").update(is_active=False)
            return {}

        with patch("apps.events.throughput.retained_throughput", side_effect=revoke):
            response = self.client.get(self.path(self.project), {"window": "1h"})
        self.assertIn(response.status_code, (401, 403))
