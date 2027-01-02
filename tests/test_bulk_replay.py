from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ProjectSubscription
from apps.projects.creation import create_project
from apps.webhooks.models import Account, Endpoint, Event
from tests.project_fixtures import grant_test_team


@override_settings(HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=False)
class BulkReplayTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="bulk-owner")
        self.account = Account.objects.create(name="Bulk", slug="bulk")
        AccountMembership.objects.create(account=self.account, user=self.user, role="owner")
        self.project = create_project(account_id=self.account.pk, name="Default", slug="default")
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://receiver.example.test/",
        )
        self.events = [
            Event.objects.create(
                endpoint=self.endpoint, event_type="test.event",
                payload={"index": index}, status=Event.Status.FAILED,
            )
            for index in range(2)
        ]
        self.url = f"/control/v1/projects/{self.project.pk}/events/bulk-replay/"
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.body = {
            "request_id": str(uuid4()),
            "event_ids": [str(event.pk) for event in self.events],
        }

    def test_free_is_denied_even_when_legacy_entitlement_flag_is_off(self):
        self.assertFalse(self.client.get(self.url).data["included"])
        self.assertEqual(self.client.post(self.url, self.body, format="json").status_code, 403)
        self.assertEqual(Event.objects.count(), 2)

    def test_team_replay_and_idempotent_retry(self):
        grant_test_team(self.account, self.project)
        self.assertTrue(self.client.get(self.url).data["available"])
        response = self.client.post(self.url, self.body, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["queued"], 2)
        retry = self.client.post(self.url, self.body, format="json")
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(retry.data, response.data)
        self.assertEqual(Event.objects.count(), 4)
        self.assertEqual(Event.objects.filter(replayed_from__isnull=False).count(), 2)

    def test_flex_has_bulk_replay_entitlement(self):
        ProjectSubscription.objects.filter(project=self.project).update(
            plan_code="flex", provider="direct", status="active",
            metadata={"flex_credits": 100},
        )
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["available"])

    def test_invalid_selection_does_not_replay(self):
        grant_test_team(self.account, self.project)
        invalid = {**self.body, "event_ids": [str(self.events[0].pk), str(uuid4())]}
        self.assertEqual(self.client.post(self.url, invalid, format="json").status_code, 400)
        self.assertEqual(Event.objects.count(), 2)

    def test_viewer_cannot_replay(self):
        grant_test_team(self.account, self.project)
        AccountMembership.objects.filter(account=self.account, user=self.user).update(
            role="viewer",
        )
        self.assertEqual(self.client.post(self.url, self.body, format="json").status_code, 403)
        self.assertEqual(Event.objects.count(), 2)


@override_settings(DASHBOARD_OPTIONAL_MFA=True)
class DashboardReceiptTests(TestCase):
    def setUp(self):
        from datetime import timedelta

        from django.utils import timezone

        from apps.controlplane.models import ControlToken, UserMFA

        BulkReplayTests.setUp(self)
        UserMFA.objects.create(user=self.user, encrypted_secret="", enrollment_deferred=True)
        _, raw = ControlToken.issue(
            user=self.user, name="Dashboard session", dashboard_without_mfa=True,
            login_method=ControlToken.LoginMethod.EMAIL_CODE,
            expires_at=timezone.now()+timedelta(hours=1),
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Bearer "+raw)
        self.url = self.url.replace("/v1/", "/v2/").replace("bulk-replay", "dashboard-replay")

    def test_free_manual_retry_and_selection_binding(self):
        cap = self.client.get(self.url.replace("dashboard-replay", "bulk-replay"))
        self.assertEqual(cap.data["receipt_protocol"], "django-v1")
        ids = self.body["event_ids"]
        self.body.update(mode="single", event_ids=ids[:1])
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            first = self.client.post(self.url, self.body, format="json")
            retry = self.client.post(self.url, self.body, format="json")
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(len(callbacks), 1)
        row = first.data["results"][0]
        self.assertEqual(row["source_id"], ids[0])
        self.assertEqual(row["status"], 201)
        self.assertEqual(retry.data["results"], [{**row, "status": 200}])
        self.body["event_ids"] = ids[1:]
        self.assertEqual(self.client.post(self.url, self.body, format="json").status_code, 400)
        self.assertEqual(Event.objects.count(), 3)

    @patch.dict("os.environ", {"HOOKSTRIDE_GO_FLEET_WORKER_LOGIN": "hookstride_prod_go_worker"})
    def test_unassigned_go_fleet_never_submits_to_django(self):
        cap = self.client.get(self.url.replace("dashboard-replay", "bulk-replay"))
        self.assertNotIn("receipt_protocol", cap.data)
        self.body.update(mode="single", event_ids=self.body["event_ids"][:1])
        self.assertEqual(self.client.post(self.url, self.body, format="json").status_code, 403)
        self.assertEqual(Event.objects.count(), 2)

    def test_paid_only_bulk_and_go_exclusion(self):
        self.body["mode"] = "bulk"
        self.assertEqual(self.client.post(self.url, self.body, format="json").status_code, 403)
        grant_test_team(self.account, self.project)
        with override_settings(GO_DELIVERY_PROJECT_ID=str(self.project.pk)):
            self.assertEqual(self.client.post(self.url, self.body, format="json").status_code, 409)
        response = self.client.post(self.url, self.body, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["queued"], 2)
        self.assertEqual([r["source_id"] for r in response.data["results"]],
                         sorted(self.body["event_ids"]))
        self.assertEqual(Event.objects.count(), 4)
