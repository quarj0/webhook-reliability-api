from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.plan_policy import AUTO_REPLAY_ON_RECOVERY, AUTO_REPLAY_SCHEDULED
from apps.controlplane.models import AccountMembership, ProjectSubscription
from apps.destinations.auto_replay import replay_policy_identity
from apps.destinations.models import ProjectReplayRuntime
from apps.webhooks.models import Account, Endpoint, Project


class ConfigurableRecoverySettingsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="replay-settings-owner")
        self.account = Account.objects.create(name="Replay settings", slug="replay-settings")
        self.membership = AccountMembership.objects.create(
            account=self.account, user=self.user, role="owner",
        )
        self.project = Project.objects.create(
            account=self.account, name="Replay scope", slug="replay-scope",
            django_admission_epoch=uuid4(),
        )
        self.plan = ProjectSubscription.objects.create(
            project=self.project, provider="manual", plan_code="team",
            current_period_end=timezone.now() + timedelta(days=3),
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://receiver.example.invalid",
        )
        self.other_account = Account.objects.create(name="Other", slug="other-replay")
        self.other_project = Project.objects.create(
            account=self.other_account, name="Other", slug="other",
        )
        self.other_endpoint = Endpoint.objects.create(
            project=self.other_project, name="Other receiver",
            url="https://other.example.invalid",
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.url = f"/control/v2/projects/{self.project.pk}/recovery-settings/"

    def receipt(self, *, plan="team", epoch=None, seconds=60):
        return ProjectReplayRuntime.objects.update_or_create(
            project=self.project,
            defaults={
                "plan": plan,
                "handoff_epoch": epoch or self.project.django_admission_epoch,
                "verified_until": timezone.now() + timedelta(seconds=seconds),
                "policies": {str(self.endpoint.pk): replay_policy_identity(self.endpoint)},
            },
        )[0]

    def patch(self, **kwargs):
        return self.client.patch(
            self.url,
            {"enabled": True, "destination_id": str(self.endpoint.pk), **kwargs},
            format="json",
        )

    def test_paid_runtime_readback_and_preference_change(self):
        before = self.client.get(self.url)
        self.assertEqual(before.status_code, 200)
        self.assertTrue(before.data["included"])
        self.assertFalse(before.data["configurable"])
        self.assertFalse(before.data["destinations"][0]["effective"])
        self.assertEqual(self.patch(
            trigger=AUTO_REPLAY_SCHEDULED, max_replays_per_event=10,
        ).status_code, 403)

        self.receipt()
        current = self.client.get(self.url).data
        self.assertTrue(current["configurable"])
        self.assertEqual(current["plan_max_replays_per_event"], 10)
        self.assertEqual(current["available_triggers"], [
            AUTO_REPLAY_ON_RECOVERY, AUTO_REPLAY_SCHEDULED,
        ])
        self.assertTrue(current["destinations"][0]["effective"])
        original_epoch = self.endpoint.auto_replay_epoch
        saved = self.patch(trigger=AUTO_REPLAY_SCHEDULED, max_replays_per_event=10)
        self.assertEqual(saved.status_code, 200, saved.data)
        self.assertFalse(saved.data["destinations"][0]["effective"])
        self.endpoint.refresh_from_db()
        self.assertNotEqual(self.endpoint.auto_replay_epoch, original_epoch)
        self.assertEqual(self.endpoint.auto_replay_max_replays, 10)
        self.receipt()
        self.assertTrue(self.client.get(self.url).data["destinations"][0]["effective"])

    def test_free_and_flex_caps_and_trigger_boundaries(self):
        self.plan.plan_code = "flex"
        self.plan.save(update_fields=["plan_code"])
        self.receipt(plan="flex")
        snapshot = self.client.get(self.url).data
        self.assertEqual(snapshot["plan_max_replays_per_event"], 3)
        self.assertEqual(snapshot["available_triggers"], [AUTO_REPLAY_ON_RECOVERY])
        for trigger, cap in ((AUTO_REPLAY_SCHEDULED, 1), (AUTO_REPLAY_ON_RECOVERY, 4)):
            self.assertEqual(
                self.patch(trigger=trigger, max_replays_per_event=cap).status_code, 400,
            )
        self.assertEqual(
            self.patch(trigger=AUTO_REPLAY_ON_RECOVERY, max_replays_per_event=3).status_code, 200,
        )
        self.plan.plan_code = "free"
        self.plan.save(update_fields=["plan_code"])
        stale = self.client.get(self.url).data
        self.assertFalse(stale["configurable"])
        self.assertFalse(stale["destinations"][0]["effective"])
        self.assertEqual(stale["plan_max_replays_per_event"], 0)
        self.assertEqual(self.patch().status_code, 403)
        self.assertEqual(self.patch(enabled=False).status_code, 200)

    def test_wrong_project_viewer_stale_epoch_and_expiry(self):
        self.receipt(epoch=uuid4())
        self.assertFalse(self.client.get(self.url).data["configurable"])
        self.receipt(seconds=-1)
        self.assertFalse(self.client.get(self.url).data["configurable"])
        self.receipt()
        self.assertEqual(self.patch(
            destination_id=str(self.other_endpoint.pk),
            trigger=AUTO_REPLAY_SCHEDULED, max_replays_per_event=10,
        ).status_code, 400)
        self.assertEqual(self.client.get(
            f"/control/v2/projects/{self.other_project.pk}/recovery-settings/"
        ).status_code, 404)
        self.membership.role = "viewer"
        self.membership.save(update_fields=["role"])
        self.assertEqual(self.patch(
            trigger=AUTO_REPLAY_SCHEDULED, max_replays_per_event=10,
        ).status_code, 403)
        self.other_endpoint.refresh_from_db()
        self.assertEqual(self.other_endpoint.auto_replay_max_replays, 1)

    def test_strict_shape_and_changed_receiver_not_effective_until_readback(self):
        self.receipt()
        for args in (
            {"trigger": AUTO_REPLAY_SCHEDULED},
            {"max_replays_per_event": "10", "trigger": AUTO_REPLAY_SCHEDULED},
            {"max_replays_per_event": True, "trigger": AUTO_REPLAY_SCHEDULED},
            {
                "trigger": AUTO_REPLAY_SCHEDULED, "max_replays_per_event": 10,
                "project_id": "foreign",
            },
        ):
            self.assertEqual(self.patch(**args).status_code, 400)
        self.endpoint.url = "https://changed.example.invalid"
        self.endpoint.save(update_fields=["url", "updated_at"])
        self.assertFalse(self.client.get(self.url).data["destinations"][0]["effective"])
