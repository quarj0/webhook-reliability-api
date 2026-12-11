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
