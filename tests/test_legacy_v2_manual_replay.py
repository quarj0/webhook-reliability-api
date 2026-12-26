from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken
from apps.events import go_dashboard_replay
from apps.projects.creation import create_project
from apps.webhooks.models import Account, Endpoint, Event, UsageMonthly


@override_settings(HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=False)
class LegacyV2ReplayTests(TransactionTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="legacy-replay-owner")
        self.account = Account.objects.create(name="Legacy replay", slug="legacy-replay")
        self.member = AccountMembership.objects.create(
            account=self.account, user=self.user, role="developer",
        )
        self.project = create_project(account_id=self.account.pk, name="Replay", slug="replay")
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://receiver.example.test/",
        )
        self.source, self.other = [
            Event.objects.create(
                endpoint=self.endpoint, event_type="test.event",
                payload={"secret": "not-returned"}, status=Event.Status.FAILED,
            ) for _ in range(2)
        ]
        _, raw = ControlToken.issue(
            user=self.user, name="Dashboard session", mfa_verified=True,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
        self.request_id = str(uuid4())

    def submit(self, event=None, **kwargs):
        event = event or self.source.pk
        body = kwargs if kwargs else {"request_id": self.request_id}
        return self.client.post(
            f"/control/v2/projects/{self.project.pk}/events/{event}/replay/",
            body, format="json",
        )

    def test_legacy_receipt_is_exact_once_across_handoff_and_scope(self):
        self.assertEqual(self.submit(request_id="invalid").status_code, 400)
        with patch("apps.events.api_views.deliver_event.delay") as dispatch:
            first = self.submit()
            self.assertEqual(first.status_code, 201, first.data)
            self.assertEqual(set(first.data), {"id", "source_id", "status"})
            replay = Event.objects.get(pk=first.data["id"])
            self.assertEqual(replay.replayed_from_id, self.source.pk)
            dispatch.assert_called_once_with(str(replay.pk))
            dispatch.reset_mock()
            again = self.submit()
            self.assertEqual(again.status_code, 200, again.data)
            self.assertEqual(again.data, {**first.data, "status": 200})
            self.assertEqual(self.submit(event=self.other.pk).status_code, 400)
            self.assertEqual(self.submit(event=uuid4(), request_id=str(uuid4())).status_code, 404)
            self.project.django_admission_epoch = uuid4()
            self.project.save(update_fields=["django_admission_epoch"])
            with patch("apps.events.go_dashboard_replay.replay") as go:
                self.assertEqual(self.submit().data, again.data)
                go.assert_not_called()
            self.member.role = "viewer"
            self.member.save(update_fields=["role"])
            self.assertEqual(self.submit().status_code, 403)
            dispatch.assert_not_called()
        self.assertEqual(Event.objects.filter(replayed_from=self.source).count(), 1)
        self.assertEqual(UsageMonthly.objects.get(project=self.project).events_ingested, 1)

    def test_uncommissioned_go_pilot_cannot_admit_replay(self):
        with self.settings(GO_DASHBOARD_PROJECT_ID=str(self.project.pk)), patch(
            "apps.events.go_dashboard_replay.replay",
            side_effect=go_dashboard_replay.GoReplayUnavailable,
        ) as go:
            self.assertEqual(self.submit().status_code, 404)
            go.assert_not_called()
        self.assertFalse(Event.objects.filter(replayed_from__isnull=False).exists())
        self.assertFalse(
            UsageMonthly.objects.filter(project=self.project, events_ingested__gt=0).exists(),
        )
