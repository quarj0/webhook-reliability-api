"""Register HTTP destination and outage policy in one authorized transaction."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.billing.plan_policy import AUTO_REPLAY_ON_RECOVERY, AUTO_REPLAY_SCHEDULED
from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription, UserMFA
from apps.destinations.models import ProjectReplayRuntime
from apps.webhooks.models import Account, Endpoint, Project


class DestinationRegistrationReplayFixture:
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username="outage-registration-owner")
        self.account = Account.objects.create(name="Replay account", slug="outage-registration")
        self.member = AccountMembership.objects.create(
            account=self.account, user=self.owner, role="owner",
        )
        self.project = Project.objects.create(
            account=self.account, name="Project", slug="registration",
            django_admission_epoch=uuid4(),
        )
        self.plan = ProjectSubscription.objects.create(
            project=self.project, provider="manual", plan_code="team",
            current_period_end=timezone.now() + timedelta(days=3),
        )
        self.other = Project.objects.create(
            account=Account.objects.create(name="Other", slug="other-outage-registration"),
            name="Other", slug="other", django_admission_epoch=uuid4(),
        )
        UserMFA.objects.create(
            user=self.owner, encrypted_secret="fixture-only", confirmed_at=timezone.now(),
        )
        _, self.token = ControlToken.issue(
            user=self.owner, name="Tests", expires_at=timezone.now()+timedelta(hours=1),
            mfa_verified=True,
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.token}")
        self.url = f"/control/v2/projects/{self.project.pk}/destinations/"
        self.recovery = f"/control/v2/projects/{self.project.pk}/recovery-settings/"
        validate = patch("apps.webhooks.serializers.validate_public_webhook_url")
        reachable = patch("apps.destinations.api_views.require_reachable_destination")
        self.validate = validate.start()
        self.reachable = reachable.start()
        self.addCleanup(validate.stop)
        self.addCleanup(reachable.stop)

    def receipt(self, plan="team", *, seconds=60):
        ProjectReplayRuntime.objects.update_or_create(
            project=self.project, defaults={
                "plan": plan, "handoff_epoch": self.project.django_admission_epoch,
                "verified_until": timezone.now()+timedelta(seconds=seconds), "policies": {},
            },
        )

    def post(self, **extra):
        return self.client.post(self.url, {
            "name": "Receiver", "url": "https://receiver.example.invalid/hook", **extra,
        }, format="json")

    def configured(self, trigger=AUTO_REPLAY_SCHEDULED, cap=9):
        return {
            "auto_replay_enabled": True, "auto_replay_trigger": trigger,
            "auto_replay_max_replays": cap,
        }

    def assert_created(self, response):
        self.assertEqual(response.status_code, 201, response.data)
        return Endpoint.objects.get(project=self.project, pk=response.data["destination"]["id"])

class DestinationRegistrationReplayTests(DestinationRegistrationReplayFixture, TestCase):
    def test_inherit_unset_and_explicit_opt_out(self):
        self.receipt()
        inherited = self.assert_created(self.post())
        self.assertIsNone(inherited.auto_replay_preference)
        self.assertTrue(inherited.auto_replay_enabled)
        self.assertEqual(inherited.auto_replay_trigger, AUTO_REPLAY_ON_RECOVERY)
        self.assertEqual(inherited.auto_replay_max_replays, 1)
        disabled = self.assert_created(self.post(auto_replay_enabled=False))
        self.assertIs(disabled.auto_replay_preference, False)
        self.assertIsNone(disabled.auto_replay_epoch)
        self.assertFalse(disabled.auto_replay_enabled)

    def test_paid_config_saved_atomically_and_unconfirmed_until_runtime_readback(self):
        self.receipt()
        endpoint = self.assert_created(self.post(**self.configured()))
        self.assertIs(endpoint.auto_replay_preference, True)
        self.assertEqual(endpoint.auto_replay_trigger, AUTO_REPLAY_SCHEDULED)
        self.assertEqual(endpoint.auto_replay_max_replays, 9)
        self.assertIsNotNone(endpoint.auto_replay_epoch)
        row = next(
            row for row in self.client.get(self.recovery).data["destinations"]
            if row["id"] == str(endpoint.pk)
        )
        self.assertTrue(row["enabled"])
        self.assertFalse(row["effective"])
        self.assertEqual(row["max_replays_per_event"], 9)

    def test_flex_invalid_caps_and_trigger_and_strict_shape_never_create(self):
        self.plan.plan_code = "flex"
        self.plan.save(update_fields=["plan_code"])
        self.receipt("flex")
        for body in (
            self.configured(AUTO_REPLAY_SCHEDULED, 1),
            self.configured(AUTO_REPLAY_ON_RECOVERY, 4),
            self.configured(AUTO_REPLAY_ON_RECOVERY, True),
            self.configured(AUTO_REPLAY_ON_RECOVERY, "3"),
            {"auto_replay_enabled": True, "auto_replay_trigger": AUTO_REPLAY_ON_RECOVERY},
            {"auto_replay_enabled": False, "auto_replay_trigger": AUTO_REPLAY_ON_RECOVERY,
             "auto_replay_max_replays": 1},
        ):
            with self.subTest(body=body):
                result = self.post(**body)
                self.assertEqual(result.status_code, 400, result.data)
                self.assertFalse(Endpoint.objects.filter(project=self.project).exists())
        endpoint = self.assert_created(self.post(**self.configured(AUTO_REPLAY_ON_RECOVERY, 3)))
        self.assertEqual(endpoint.auto_replay_max_replays, 3)

    def test_free_stale_runtime_and_scope_never_create_enabled_policy(self):
        self.receipt(seconds=-1)
        self.assertEqual(self.post(**self.configured()).status_code, 403)
        self.receipt()
        foreign = self.client.post(
            f"/control/v2/projects/{self.other.pk}/destinations/",
            {"name": "Foreign", "url": "https://example.invalid/hook", **self.configured()},
            format="json",
        )
        self.assertEqual(foreign.status_code, 404)
        self.member.role = "viewer"
        self.member.save(update_fields=["role"])
        self.assertEqual(self.post(**self.configured()).status_code, 403)
        self.member.role = "owner"
        self.member.save(update_fields=["role"])
        self.plan.plan_code = "free"
        self.plan.save(update_fields=["plan_code"])
        self.assertEqual(self.post(**self.configured()).status_code, 403)
        self.assertFalse(Endpoint.objects.exists())

    def test_plan_and_role_rechecked_after_preflight_before_insert(self):
        self.receipt()

        def downgrade(*unused):
            ProjectSubscription.objects.filter(pk=self.plan.pk).update(plan_code="free")

        self.reachable.side_effect = downgrade
        self.assertEqual(self.post(**self.configured()).status_code, 403)
        self.plan.plan_code = "team"
        self.plan.save(update_fields=["plan_code"])

        def demote(*unused):
            AccountMembership.objects.filter(pk=self.member.pk).update(role="viewer")

        self.reachable.side_effect = demote
        self.assertEqual(self.post(**self.configured()).status_code, 403)
        self.assertFalse(Endpoint.objects.exists())

    def test_polling_rejects_any_explicit_outage_settings(self):
        self.receipt()
        for body in (self.configured(), {"auto_replay_enabled": False}):
            response = self.client.post(self.url, {
                "name": "Polling", "transport": "polling", **body,
            }, format="json")
            self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Endpoint.objects.exists())

    def test_contract_failure_rolls_back_destination_and_policy(self):
        self.receipt()
        with (
            patch("apps.destinations.api_views.atomic_destination_contract_available",
                  return_value=True),
            patch("apps.destinations.api_views.EndpointDeliveryContractSerializer.create",
                  side_effect=ValidationError("Fixture contract rejected.")),
        ):
            response = self.post(**self.configured(), delivery_contract={"auth_mode": "signed"})
        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Endpoint.objects.exists())


class DestinationRegistrationReplayConcurrencyTests(
    DestinationRegistrationReplayFixture, TransactionTestCase,
):
    def test_concurrent_workspace_downgrade_blocks_registration_before_insert(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires real PostgreSQL row locks")
        self.receipt()
        at_lock = Event()

        def observed_lock(*args, **kwargs):
            at_lock.set()
            return lock_workspace(*args, **kwargs)

        def register():
            close_old_connections()
            try:
                client = APIClient()
                client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.token}")
                result = client.post(self.url, {
                    "name": "Receiver", "url": "https://receiver.example.invalid/hook",
                    **self.configured(),
                }, format="json")
                return result.status_code
            finally:
                close_old_connections()

        with (
            patch("apps.destinations.api_views.lock_workspace", side_effect=observed_lock),
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            with transaction.atomic():
                lock_workspace(self.account.pk, require_active=True)
                future = executor.submit(register)
                self.assertTrue(at_lock.wait(10), "Registration never reached workspace lock")
                self.assertFalse(future.done())
                ProjectSubscription.objects.filter(pk=self.plan.pk).update(plan_code="free")
            self.assertEqual(future.result(timeout=10), 403)
        self.assertFalse(Endpoint.objects.exists())
