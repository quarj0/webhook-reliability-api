import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection
from django.test import TransactionTestCase
from django.utils import timezone

from apps.alerts.django_recovery_dispatch import (
    NOTICE_RETENTION,
    prune_django_recovery_notice_batch,
    run_django_recovery_batch,
)
from apps.alerts.django_recovery_reservations import reserve_django_recovery
from apps.alerts.models import (
    AlertChannelDelivery,
    DjangoDestinationRecoveryNotice,
    DjangoRecoveryAuthority,
    FailureAlertRateWindow,
    ProjectAlertChannel,
    ProjectAlertChannelMode,
    RecoveryAlertOutbox,
    RecoveryAlertPreference,
)
from apps.alerts.recovery_tasks import deliver_recovery_alerts
from apps.controlplane.models import AccountMembership, ProjectSubscription, UserMFA
from apps.webhooks.models import Account, Endpoint, Event, Project


class DjangoRecoveryObservationTests(TransactionTestCase):
    """Historical notices remain readable after the producer is retired."""

    def setUp(self):
        account = Account.objects.create(name="Recovery fixture", slug="django-recovery")
        project = Project.objects.create(account=account, name="Project", slug="fixture")
        self.endpoint = Endpoint.objects.create(
            project=project, name="Receiver", url="https://example.test/fixture",
        )

    def make_private_recovery(self):
        project = self.endpoint.project
        owner = get_user_model().objects.create_user(
            username="owner@example.net", email="owner@example.net",
        )
        AccountMembership.objects.create(
            account=project.account, user=owner, role=AccountMembership.Role.OWNER,
        )
        UserMFA.objects.create(
            user=owner, encrypted_secret="fixture", confirmed_at=timezone.now(),
        )
        ProjectSubscription.objects.update_or_create(
            project=project, defaults={"provider": "direct", "plan_code": "team"},
        )
        preference = RecoveryAlertPreference.objects.create(
            project=project, owner=owner, enabled=True, enabled_at=timezone.now(),
        )
        from apps.webhooks.models import DeliveryAttempt

        authority = DjangoRecoveryAuthority.objects.create(project=project, enabled=True)
        for status, kind in [(503, "destination_unavailable"), (204, "delivery_recovered")]:
            event = Event.objects.create(
                endpoint=self.endpoint, event_type="fixture", payload={},
                status="delivered" if status == 204 else "failed",
            )
            attempt = DeliveryAttempt.objects.create(
                event=event, status_code=status, attempt_number=1,
            )
            notice = DjangoDestinationRecoveryNotice.objects.create(
                attempt=attempt, kind=kind, observed_at=timezone.now(),
                destination=self.endpoint, destination_version=self.endpoint.updated_at,
                authority_generation=authority.generation,
            )
        return preference, notice

    @staticmethod
    def reserve_from_worker(notice_id):
        close_old_connections()
        try:
            return reserve_django_recovery(notice_id)
        finally:
            close_old_connections()

    def test_concurrent_recovery_reserves_once_without_entering_the_go_sender(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL reservation row locking.")
        preference, notice = self.make_private_recovery()
        with ThreadPoolExecutor(max_workers=2) as pool:
            ids = list(pool.map(self.reserve_from_worker, (notice.pk, notice.pk)))
        self.assertIsNotNone(ids[0])
        self.assertEqual(ids[0], ids[1])
        outbox = RecoveryAlertOutbox.objects.get()
        self.assertIsNone(outbox.sequence)
        self.assertEqual(outbox.django_notice_id, notice.pk)
        self.assertEqual(FailureAlertRateWindow.objects.get().reserved_count, 1)
        preference.refresh_from_db()
        self.assertEqual(preference.last_sequence, 0)
        with (
            self.settings(GO_RECOVERY_ALERTS_ENABLED=True,
                          GO_DASHBOARD_PROJECT_ID=str(preference.project_id)),
            patch("apps.alerts.recovery_tasks.send_recovery_email") as send,
        ):
            deliver_recovery_alerts()
        send.assert_not_called()
        outbox.refresh_from_db()
        self.assertEqual(outbox.status, "pending")

    def test_reservation_rejects_ineligible_owner_preference_and_stale_runtime(self):
        preference, notice = self.make_private_recovery()
        member = AccountMembership.objects.get(user=preference.owner)
        member.role = AccountMembership.Role.VIEWER
        member.save(update_fields=["role"])
        self.assertIsNone(reserve_django_recovery(notice.pk))
        member.role = AccountMembership.Role.OWNER
        member.save(update_fields=["role"])
        with self.settings(GO_DASHBOARD_PROJECT_ID=str(preference.project_id)):
            self.assertIsNone(reserve_django_recovery(notice.pk))
        sub = ProjectSubscription.objects.get(project=preference.project)
        sub.plan_code = "free"
        sub.save(update_fields=["plan_code"])
        self.assertIsNone(reserve_django_recovery(notice.pk))
        sub.plan_code = "team"
        sub.save(update_fields=["plan_code"])
        preference.enabled = False
        preference.save(update_fields=["enabled"])
        self.assertIsNone(reserve_django_recovery(notice.pk))
        preference.enabled = True
        preference.enabled_at = timezone.now()
        preference.save(update_fields=["enabled", "enabled_at"])
        self.assertIsNone(reserve_django_recovery(notice.pk))
        self.assertFalse(RecoveryAlertOutbox.objects.exists())
        self.assertFalse(FailureAlertRateWindow.objects.exists())

    def enable_fixture_fanout(self, preference):
        ProjectAlertChannelMode.objects.create(project=preference.project)
        return ProjectAlertChannel.objects.create(
            project=preference.project, owner=preference.owner, kind="email", enabled=True,
        )

    def test_private_batch_sends_exactly_one_recovery_email_and_prunes_settled(self):
        preference, notice = self.make_private_recovery()
        self.enable_fixture_fanout(preference)
        with patch("apps.alerts.recovery_tasks.send_recovery_email") as send:
            cursor = run_django_recovery_batch(preference.project_id)
            self.assertEqual(cursor, notice.pk)
            run_django_recovery_batch(preference.project_id)
            send.assert_called_once()
        outgoing = send.call_args.args[0]
        self.assertEqual(outgoing.kind, "delivery_recovered")
        self.assertEqual(outgoing.destination_id, self.endpoint.pk)
        self.assertEqual(RecoveryAlertOutbox.objects.get().status, "sent")
        self.assertEqual(FailureAlertRateWindow.objects.get().reserved_count, 1)
        self.assertEqual(prune_django_recovery_notice_batch(), 0)
        self.assertEqual(
            prune_django_recovery_notice_batch(
                now=timezone.now() + NOTICE_RETENTION + NOTICE_RETENTION,
            ),
            2,
        )
        self.assertFalse(RecoveryAlertOutbox.objects.exists())

    def test_private_dispatch_revalidates_channel_revision_after_claim(self):
        from apps.alerts import fanout_worker

        preference, _ = self.make_private_recovery()
        channel = self.enable_fixture_fanout(preference)
        authorize = fanout_worker._authorize
        calls = 0

        def rotate_before_send(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                ProjectAlertChannel.objects.filter(pk=channel.pk).update(revision=uuid.uuid4())
            return authorize(*args, **kwargs)

        with (
            patch("apps.alerts.fanout_worker._authorize", side_effect=rotate_before_send),
            patch("apps.alerts.recovery_tasks.send_recovery_email") as send,
        ):
            run_django_recovery_batch(preference.project_id)
        send.assert_not_called()
        self.assertEqual(calls, 2)
        self.assertEqual(RecoveryAlertOutbox.objects.get().status, "suppressed")

    def test_private_dispatch_revalidates_recovery_plan_after_claim(self):
        from apps.alerts import fanout_worker

        preference, _ = self.make_private_recovery()
        self.enable_fixture_fanout(preference)
        authorize = fanout_worker._authorize
        calls = 0

        def downgrade_before_send(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                ProjectSubscription.objects.filter(project_id=preference.project_id).update(
                    plan_code="free",
                )
            return authorize(*args, **kwargs)

        with (
            patch("apps.alerts.fanout_worker._authorize", side_effect=downgrade_before_send),
            patch("apps.alerts.recovery_tasks.send_recovery_email") as send,
        ):
            run_django_recovery_batch(preference.project_id)
        send.assert_not_called()
        self.assertEqual(calls, 2)
        self.assertEqual(RecoveryAlertOutbox.objects.get().status, "suppressed")
        self.assertEqual(AlertChannelDelivery.objects.get().status, "suppressed")

    def test_retention_holds_live_claim_and_removes_expired_pending_source(self):
        preference, notice = self.make_private_recovery()
        self.enable_fixture_fanout(preference)
        self.assertIsNotNone(reserve_django_recovery(notice.pk))
        child = AlertChannelDelivery.objects.get()
        future = timezone.now() + NOTICE_RETENTION + timedelta(days=1)
        child.status = "sending"
        child.lease_until = future + timedelta(seconds=30)
        child.save(update_fields=["status", "lease_until"])
        self.assertEqual(prune_django_recovery_notice_batch(now=future), 1)
        self.assertTrue(DjangoDestinationRecoveryNotice.objects.filter(pk=notice.pk).exists())
        self.assertEqual(
            prune_django_recovery_notice_batch(now=future + timedelta(minutes=1)), 1,
        )
        self.assertFalse(RecoveryAlertOutbox.objects.exists())
