from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase

from apps.billing.plan_policy import (
    AUTO_REPLAY_ON_RECOVERY,
    AUTO_REPLAY_SCHEDULED,
    auto_replay_plan_limits,
)
from apps.destinations.auto_replay import (
    AUTO_REPLAY_PLANS,
    configured_auto_replay,
    validate_auto_replay_configuration,
)
from apps.destinations.recovery_settings import snapshot
from apps.webhooks.models import Account, Endpoint, Project


class AutoReplayPlanPolicyTests(SimpleTestCase):
    def test_approved_plan_ceilings_and_trigger_modes(self):
        self.assertEqual(AUTO_REPLAY_PLANS, {"flex", "team", "custom"})
        self.assertEqual(auto_replay_plan_limits("free").max_replays_per_event, 0)
        self.assertEqual(auto_replay_plan_limits("free").triggers, ())
        self.assertEqual(auto_replay_plan_limits("flex").max_replays_per_event, 3)
        self.assertEqual(auto_replay_plan_limits("flex").triggers, (AUTO_REPLAY_ON_RECOVERY,))
        self.assertEqual(auto_replay_plan_limits("team").max_replays_per_event, 10)
        self.assertEqual(
            auto_replay_plan_limits("team").triggers,
            (AUTO_REPLAY_ON_RECOVERY, AUTO_REPLAY_SCHEDULED),
        )
        self.assertEqual(auto_replay_plan_limits("custom"), auto_replay_plan_limits("team"))
        for plan in ("unknown", "enterprise", "", None):
            self.assertEqual(auto_replay_plan_limits(plan).max_replays_per_event, 0)

    def test_validation_rejects_ineligible_modes_and_caps(self):
        for plan, trigger, cap in (
            ("free", AUTO_REPLAY_ON_RECOVERY, 1),
            ("flex", AUTO_REPLAY_ON_RECOVERY, 4),
            ("flex", AUTO_REPLAY_SCHEDULED, 1),
            ("team", AUTO_REPLAY_SCHEDULED, 11),
            ("custom", AUTO_REPLAY_SCHEDULED, 11),
            ("team", "unrecognized", 1),
            ("team", AUTO_REPLAY_ON_RECOVERY, True),
            ("team", AUTO_REPLAY_ON_RECOVERY, "3"),
            ("team", AUTO_REPLAY_ON_RECOVERY, 0),
        ):
            with (
                self.subTest(plan=plan, trigger=trigger, cap=cap),
                self.assertRaises(ValidationError),
            ):
                validate_auto_replay_configuration(plan, trigger, cap)
        for plan, trigger, cap in (
            ("flex", AUTO_REPLAY_ON_RECOVERY, 3),
            ("team", AUTO_REPLAY_ON_RECOVERY, 5),
            ("team", AUTO_REPLAY_SCHEDULED, 10),
            ("custom", AUTO_REPLAY_SCHEDULED, 10),
        ):
            with self.subTest(plan=plan, trigger=trigger, cap=cap):
                config = validate_auto_replay_configuration(plan, trigger, cap)
                self.assertEqual(config.max_replays_per_event, cap)
                self.assertEqual(config.trigger, trigger)
                self.assertEqual(config.window_hours, 48)

    def test_downgrades_and_opt_out_do_not_expand_saved_authority(self):
        endpoint = Endpoint(
            auto_replay_trigger=AUTO_REPLAY_SCHEDULED, auto_replay_max_replays=10,
        )
        self.assertEqual(configured_auto_replay(endpoint, "team").max_replays_per_event, 10)
        self.assertEqual(configured_auto_replay(endpoint, "custom").max_replays_per_event, 10)
        self.assertIsNone(configured_auto_replay(endpoint, "flex"))
        self.assertIsNone(configured_auto_replay(endpoint, "free"))
        endpoint.auto_replay_enabled = False
        self.assertIsNone(configured_auto_replay(endpoint, "team"))
        self.assertEqual(endpoint.auto_replay_max_replays, 10)
        self.assertEqual(endpoint.auto_replay_trigger, AUTO_REPLAY_SCHEDULED)


class AutoReplayPolicyPersistenceTests(TestCase):
    def setUp(self):
        account = Account.objects.create(name="Replay", slug="replay-policy")
        project = Project.objects.create(account=account, name="Replay", slug="replay")
        self.endpoint = Endpoint.objects.create(
            project=project, name="Receiver", url="https://receiver.example.invalid",
        )

    def test_existing_runtime_defaults_are_preserved(self):
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.auto_replay_trigger, AUTO_REPLAY_ON_RECOVERY)
        self.assertEqual(self.endpoint.auto_replay_max_replays, 1)
        self.assertTrue(self.endpoint.auto_replay_enabled)

    def test_recovery_snapshot_matches_production_window_without_extending_testing(self):
        project = self.endpoint.project
        self.assertEqual(snapshot(project)["window_hours"], 48)
        # The current execution schema permits persisted production projects
        # only. Exercise the reporting boundary without admitting test work.
        project.environment = Project.Environment.TESTING
        self.assertEqual(snapshot(project)["window_hours"], 24)
        self.assertFalse(snapshot(project)["available"])

    def test_database_rejects_invalid_caps_and_triggers(self):
        for change in (
            {"auto_replay_max_replays": 0},
            {"auto_replay_max_replays": 11},
            {"auto_replay_trigger": "unknown"},
        ):
            with (
                self.subTest(change=change),
                self.assertRaises(IntegrityError),
                transaction.atomic(),
            ):
                Endpoint.objects.filter(pk=self.endpoint.pk).update(**change)
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.auto_replay_max_replays, 1)
        self.assertEqual(self.endpoint.auto_replay_trigger, AUTO_REPLAY_ON_RECOVERY)
